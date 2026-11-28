"""Deterministic generator for Tunewave's fictional ticket history (`make seed`).

Every name, email, artist and ticket is invented. The file is realistic enough to
exercise the import pipeline (mixed department spellings, a few empty tickets,
unparseable dates, exact duplicates, priority values the importer doesn't know) and the
issue-tree generator (Stage B): tickets are written about ~40 distinct customer issues,
in several phrasings each, with some Hinglish, greetings, signatures, quoted replies,
contact details and order references that `relay_ml.text.redact` must strip, a share
of vague tickets that belong to no issue, and a few tickets filed under the wrong team.
"""

import csv
import random
from dataclasses import dataclass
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
NAMES = ["Priya", "Rahul", "Ana", "Tom", "Wanjiru", "Marco", "Aisha", "Li", "Sofia", "Dev"]


@dataclass(frozen=True)
class Issue:
    department: str
    weight: float
    subjects: tuple[str, ...]
    bodies: tuple[str, ...]
    priorities: tuple[float, float, float, float] = (0.05, 0.2, 0.5, 0.25)  # P1..P4


ISSUES: list[Issue] = [
    # --- Billing ------------------------------------------------------------------------
    Issue(
        "Billing",
        1.4,
        ("Charged twice for {plan}", "Double charge this month", "Two payments taken"),
        (
            "I was charged twice this month for my {plan} plan. Please refund the extra payment.",
            "My bank statement shows two identical Tunewave payments on the same day.",
            "You took the {plan} subscription fee two times. I only have one account.",
            "Mujhe is month do baar charge kiya gaya hai, please ek payment refund kar do.",
        ),
        (0.05, 0.35, 0.45, 0.15),
    ),
    Issue(
        "Billing",
        1.0,
        ("Refund for {plan} renewal", "Renewed after I cancelled", "Want my money back"),
        (
            "My renewal went through yesterday but I cancelled last week. I'd like a refund.",
            "I cancelled {plan} before the renewal date and was still charged. Please refund.",
            "The annual renewal charged me even though I turned off auto-renew.",
        ),
    ),
    Issue(
        "Billing",
        1.0,
        ("Payment failed but money deducted", "Payment error, amount debited"),
        (
            "The payment failed in the app but my bank shows the amount was deducted.",
            "App said 'payment unsuccessful' but the money left my account via UPI.",
            "Payment fail ho gaya par paisa account se cut gaya, subscription bhi active nahi hai.",
        ),
        (0.08, 0.4, 0.4, 0.12),
    ),
    Issue(
        "Billing",
        0.8,
        ("Can't update my card", "Card details won't save", "Change payment method"),
        (
            "I'm trying to change my card details and the page just reloads without saving.",
            "My old card expired and the new one is rejected on the payment page.",
            "How do I switch from card to UPI for my {plan} plan? The option is greyed out.",
        ),
    ),
    Issue(
        "Billing",
        0.6,
        ("Student discount not applied", "Student plan verification"),
        (
            "I verified as a student but I'm still paying the full Premium price.",
            "The student verification page keeps saying my university isn't eligible.",
        ),
    ),
    Issue(
        "Billing",
        0.5,
        ("Invoice needed for {plan}", "GST invoice request", "Receipt for my payment"),
        (
            "I need a proper invoice with my company details for the {plan} payment.",
            "Can you send a GST invoice for the last three months?",
            "Where can I download receipts for my subscription payments?",
        ),
        (0.0, 0.05, 0.45, 0.5),
    ),
    Issue(
        "Billing",
        0.6,
        ("Price went up without notice", "Why is my plan more expensive"),
        (
            "My {plan} price increased this month and I never got an email about it.",
            "I'm being charged more than the price shown when I signed up.",
        ),
        (0.0, 0.1, 0.5, 0.4),
    ),
    # --- Accounts & Security -----------------------------------------------------------
    Issue(
        "Accounts & Security",
        1.1,
        ("Can't log in after password reset", "Password reset not working", "Login fails"),
        (
            "I reset my password but the app still says my credentials are wrong.",
            "The password reset link says it has expired every time I click it.",
            "Password change kiya phir bhi login nahi ho raha, 'incorrect password' aata hai.",
        ),
        (0.05, 0.35, 0.45, 0.15),
    ),
    Issue(
        "Accounts & Security",
        0.7,
        ("Someone changed my account email", "Account hacked", "Unknown email on my account"),
        (
            "I got an email saying my account email changed. I didn't do that. Please help.",
            "Someone took over my account and changed the email and password.",
            "My account now shows an email address I don't own and my playlists are gone.",
        ),
        (0.35, 0.45, 0.15, 0.05),
    ),
    Issue(
        "Accounts & Security",
        0.6,
        ("Suspicious login from {city}", "Login from a device I don't know"),
        (
            "There's a login from {city} I don't recognise. How do I sign out all devices?",
            "I got a new sign-in alert from {city}. I've never been there.",
        ),
        (0.2, 0.4, 0.3, 0.1),
    ),
    Issue(
        "Accounts & Security",
        0.8,
        ("Two-step code never arrives", "Verification code not received", "No OTP"),
        (
            "The verification code never arrives by SMS or email.",
            "I'm stuck on the two-step screen because the six-digit code doesn't come.",
            "OTP nahi aa raha hai SMS par, already 5 baar try kar liya.",
        ),
    ),
    Issue(
        "Accounts & Security",
        0.5,
        ("Delete my account and data", "Close my account", "Remove my personal data"),
        (
            "Please delete my account and all the data you hold about me.",
            "I want to close my Tunewave account permanently. How do I do it?",
        ),
        (0.0, 0.1, 0.5, 0.4),
    ),
    Issue(
        "Accounts & Security",
        0.4,
        ("Merge my two accounts", "Combine accounts"),
        (
            "I accidentally made two accounts with different emails. Can you merge them?",
            "I have one account from Facebook login and one with email. I want my playlists in one.",
        ),
        (0.0, 0.05, 0.45, 0.5),
    ),
    # --- Playback Engineering ----------------------------------------------------------
    Issue(
        "Playback Engineering",
        1.1,
        ("Songs skip after 30 seconds", "Tracks only play a preview", "Music keeps skipping"),
        (
            "Every song stops after about 30 seconds and skips to the next one.",
            "I only hear 30-second previews even though I'm on {plan}.",
            "Har gaana 30 second baad skip ho jata hai, premium hone ke bawajood.",
        ),
        (0.05, 0.35, 0.45, 0.15),
    ),
    Issue(
        "Playback Engineering",
        0.8,
        ("Audio crackles on {device}", "Bad sound quality", "Distorted audio"),
        (
            "Audio crackles and pops on my {device}, other apps sound fine.",
            "The sound is distorted at high volume on {device} only in Tunewave.",
            "Music sounds muffled and low quality even with the quality set to Very High.",
        ),
    ),
    Issue(
        "Playback Engineering",
        0.9,
        ("Playback stops when screen locks", "Music stops in background"),
        (
            "Music stops as soon as I lock my phone screen.",
            "When I switch to another app the song pauses after a few seconds.",
            "Screen lock karte hi music band ho jata hai.",
        ),
    ),
    Issue(
        "Playback Engineering",
        0.7,
        ("Podcast episodes buffer forever", "Podcasts won't load", "Stuck buffering"),
        (
            "Podcast episodes keep buffering and never start, music plays fine.",
            "Every episode shows a spinning circle and then 'something went wrong'.",
        ),
    ),
    Issue(
        "Playback Engineering",
        0.4,
        ("Crossfade not working", "Gapless playback broken"),
        (
            "Crossfade is turned on in settings but songs still stop and start abruptly.",
            "There's a gap between tracks on live albums even with gapless enabled.",
        ),
        (0.0, 0.05, 0.45, 0.5),
    ),
    Issue(
        "Playback Engineering",
        0.5,
        ("Volume drops randomly", "Volume keeps changing by itself"),
        (
            "The volume drops to almost nothing in the middle of songs.",
            "Some tracks are much quieter than others and the volume jumps around.",
        ),
    ),
    # --- Mobile & Devices --------------------------------------------------------------
    Issue(
        "Mobile & Devices",
        1.1,
        ("App crashes on {device}", "App keeps closing", "Crash on startup"),
        (
            "The app crashes right after the splash screen on my {device}.",
            "Tunewave closes by itself every time I open my library on {device}.",
            "App open karte hi crash ho jata hai {device} par, reinstall bhi kiya.",
        ),
        (0.1, 0.4, 0.4, 0.1),
    ),
    Issue(
        "Mobile & Devices",
        1.0,
        ("Offline downloads disappeared", "Downloaded songs gone", "Downloads won't play offline"),
        (
            "All my offline downloads vanished after the last update.",
            "My downloaded playlists say 'not available offline' on the plane.",
            "I downloaded 400 songs and now they show as not downloaded.",
        ),
    ),
    Issue(
        "Mobile & Devices",
        0.8,
        ("Can't connect to {device}", "Device not showing in Connect", "Casting fails"),
        (
            "My {device} doesn't show up in the device list any more.",
            "Casting to {device} fails with 'couldn't connect' every time.",
        ),
    ),
    Issue(
        "Mobile & Devices",
        0.5,
        ("App drains battery on {device}", "Battery usage too high"),
        (
            "Battery drains really fast while the app is in the background on my {device}.",
            "Tunewave uses 40% of my battery even when nothing is playing.",
        ),
        (0.0, 0.1, 0.5, 0.4),
    ),
    Issue(
        "Mobile & Devices",
        0.5,
        ("Car mode won't start", "Android Auto not working", "CarPlay issue"),
        (
            "Tunewave doesn't appear in Android Auto since the update.",
            "CarPlay shows a black screen when I open Tunewave in the car.",
        ),
    ),
    Issue(
        "Mobile & Devices",
        0.4,
        ("Widget not updating", "Lock screen controls missing"),
        (
            "The home screen widget shows a song from yesterday and never updates.",
            "Playback controls disappeared from my lock screen.",
        ),
        (0.0, 0.05, 0.45, 0.5),
    ),
    # --- Content & Licensing -----------------------------------------------------------
    Issue(
        "Content & Licensing",
        1.0,
        ("{artist} tracks greyed out", "Songs unavailable", "Greyed out songs in playlist"),
        (
            "All the {artist} tracks are greyed out in my library.",
            "Half of my playlist turned grey overnight and I can't play those songs.",
        ),
    ),
    Issue(
        "Content & Licensing",
        0.6,
        ("Lyrics missing for {artist}", "Lyrics not showing", "Wrong lyrics"),
        (
            "Lyrics used to show for {artist} songs but now they're gone.",
            "The lyrics on {artist}'s new single are for a different song.",
        ),
        (0.0, 0.05, 0.45, 0.5),
    ),
    Issue(
        "Content & Licensing",
        0.7,
        ("Album not available in my country", "Region locked album"),
        (
            "This album is available for my friends abroad but not here.",
            "The new {artist} album says 'not available in your country'.",
        ),
    ),
    Issue(
        "Content & Licensing",
        0.4,
        ("Claim my artist profile", "Verified artist request"),
        (
            "I'm the manager for {artist}; how do we get the verified artist profile?",
            "How can our band claim our Tunewave for Artists page?",
        ),
        (0.0, 0.05, 0.45, 0.5),
    ),
    Issue(
        "Content & Licensing",
        0.4,
        ("Wrong artwork on {artist} single", "Album cover is wrong"),
        (
            "The cover art on {artist}'s latest single belongs to another band.",
            "My album shows the wrong artwork and the wrong release year.",
        ),
        (0.0, 0.05, 0.45, 0.5),
    ),
    Issue(
        "Content & Licensing",
        0.4,
        ("Podcast removed without notice", "My podcast disappeared"),
        (
            "Our podcast was removed from Tunewave and nobody told us why.",
            "I can't find my favourite podcast any more, was it taken down?",
        ),
    ),
    # --- Trust & Safety ----------------------------------------------------------------
    Issue(
        "Trust & Safety",
        0.6,
        ("Playlist with offensive title", "Report offensive playlist"),
        (
            "There's a public playlist with a really offensive title, please remove it.",
            "A playlist cover shows hateful imagery, how do I report it?",
        ),
        (0.1, 0.3, 0.45, 0.15),
    ),
    Issue(
        "Trust & Safety",
        0.5,
        ("Account impersonating {artist}", "Fake artist profile"),
        (
            "This account is pretending to be {artist} and uploading fake tracks.",
            "Someone made a profile with my band's name and photos.",
        ),
        (0.1, 0.4, 0.4, 0.1),
    ),
    Issue(
        "Trust & Safety",
        0.4,
        ("Report abusive comments", "Harassment on my podcast"),
        (
            "Someone keeps leaving abusive comments on my podcast.",
            "A user is sending me threatening messages through playlist descriptions.",
        ),
        (0.2, 0.4, 0.3, 0.1),
    ),
    Issue(
        "Trust & Safety",
        0.4,
        ("Copyright complaint about an upload", "My song was stolen"),
        (
            "Someone uploaded my song under their own name. I want it taken down.",
            "I'm filing a copyright complaint about a track that copies our recording.",
        ),
    ),
    Issue(
        "Trust & Safety",
        0.4,
        ("Spam playlists in search results", "Scam links in playlists"),
        (
            "Search is full of spam playlists linking to scam sites.",
            "Playlists with 'free gift card' links show up when I search for {artist}.",
        ),
    ),
]

# Tickets that fit no issue: too vague, or one-offs. Built from fragments so they don't
# repeat, and should end up as noise rather than a cluster of their own.
VAGUE_SUBJECTS = [
    "Help",
    "Question",
    "Feedback",
    "Not working",
    "Urgent!!",
    "Complaint",
    "Hello",
    "",
]
VAGUE_OPENERS = [
    "I have a problem",
    "Something is wrong",
    "Need assistance",
    "Quick question",
    "This is the third time I'm writing",
    "Not happy",
    "Can someone look into this",
    "Just wanted to say",
    "Please check",
    "I'm confused",
]
VAGUE_MIDDLES = [
    "with my account",
    "since yesterday",
    "again",
    "after the update",
    "about the new design",
    "regarding my last message",
    "on my phone",
    "for a few days now",
    "with the thing I mentioned",
    "about partnerships and advertising",
    "about a sleep timer feature",
    "about your careers page",
]
VAGUE_ENDINGS = [
    "please call me back.",
    "reply soon.",
    "what should I do?",
    "is anyone there?",
    "thanks in advance.",
    "this is unacceptable.",
    "love the app otherwise.",
    "let me know.",
]


def _vague(rng: random.Random) -> tuple[str, str]:
    body = " ".join(
        [rng.choice(VAGUE_OPENERS), rng.choice(VAGUE_MIDDLES) + ",", rng.choice(VAGUE_ENDINGS)]
    )
    return rng.choice(VAGUE_SUBJECTS), body


GREETINGS = ["Hi team, ", "Hello, ", "Hey Tunewave, ", "Dear support, ", ""]
SIGNATURES = [
    "\n\nThanks,\n{name}",
    "\n\nRegards,\n{name}\n+91 98{num} {num2}",
    "\n\nSent from my iPhone",
    "\n\n--\n{name} | {email}",
]
QUOTED = "\n\nOn Mon, 3 Jun 2024 at 10:12, Tunewave Support <support@tunewave.test> wrote:\n> Thanks for contacting us. Could you share more details?\n> Tunewave Support"

PRIORITY_NAMES = ["P1", "P2", "P3", "P4"]
# Some exports use words; a few use values the importer doesn't know.
PRIORITY_WORDS = {"P1": "Urgent", "P2": "High", "P3": "Medium", "P4": "Low"}
CHANNELS = ["email", "chat", "web form", "in-app", "twitter"]
RESOLUTION_HOURS = {"P1": (1, 10), "P2": (3, 30), "P3": (8, 96), "P4": (24, 160)}
VAGUE_SHARE = 0.05
MISFILED_SHARE = 0.06


def _fill(template: str, rng: random.Random) -> str:
    return template.format(
        artist=rng.choice(ARTISTS),
        device=rng.choice(DEVICES),
        plan=rng.choice(PLANS),
        city=rng.choice(CITIES),
    )


def _decorate(body: str, rng: random.Random) -> str:
    """Wrap the body in the kind of noise real emails carry."""
    name = rng.choice(NAMES)
    body = rng.choice(GREETINGS) + body
    if rng.random() < 0.3:
        body += f" Order/ref TW-{rng.randrange(10**6):06d}."
    if rng.random() < 0.08:
        body += f" Screenshot: https://imgs.example.test/{rng.randrange(10**8):08x}.png"
    if rng.random() < 0.45:
        body += rng.choice(SIGNATURES).format(
            name=name,
            num=rng.randrange(100, 999),
            num2=rng.randrange(10000, 99999),
            email=f"{name.lower()}{rng.randrange(99)}@mail.example.test",
        )
    if rng.random() < 0.12:
        body += QUOTED
    return body


def generate(path: Path, rows: int = 18_000, seed: int = 42) -> Path:
    """Write the CSV and return its path. The same arguments always give the same file."""
    rng = random.Random(seed)  # noqa: S311 - reproducible fake data, not security
    start = datetime(2024, 1, 1, tzinfo=UTC)
    span_minutes = int(timedelta(days=700).total_seconds() // 60)
    names = list(DEPARTMENTS)
    weights = [issue.weight for issue in ISSUES]
    written: list[list[str]] = []
    path.parent.mkdir(parents=True, exist_ok=True)
    for i in range(rows):
        if rng.random() < VAGUE_SHARE:
            subject, body = _vague(rng)
            dept = rng.choice(names)
            priority = rng.choice(PRIORITY_NAMES)
        else:
            issue = rng.choices(ISSUES, weights)[0]
            subject = _fill(rng.choice(issue.subjects), rng)
            body = _fill(rng.choice(issue.bodies), rng)
            dept = issue.department
            if rng.random() < MISFILED_SHARE:
                dept = rng.choice([n for n in names if n != issue.department])
            priority = rng.choices(PRIORITY_NAMES, issue.priorities)[0]
        body = _decorate(body, rng)
        raw_dept = rng.choice(DEPARTMENTS[dept])
        opened = start + timedelta(minutes=rng.randrange(span_minutes))
        low, high = RESOLUTION_HOURS[priority]
        resolved = opened + timedelta(hours=rng.uniform(low, high)) if rng.random() < 0.93 else None
        raw_priority = PRIORITY_WORDS[priority] if rng.random() < 0.1 else priority
        created_text = opened.strftime("%Y-%m-%d %H:%M")
        resolved_text = resolved.strftime("%Y-%m-%d %H:%M") if resolved else ""

        roll = rng.random()
        if roll < 0.008:
            body = ""  # empty ticket text
        elif roll < 0.013:
            created_text = rng.choice(["yesterday", "31/31/2024", "n/a", "2024-13-45 10:00"])
        if raw_priority == "Urgent" and rng.random() < 0.5:
            raw_priority = "ASAP"  # not a priority the importer knows

        row = [
            f"TW-{100000 + i}",
            subject,
            body,
            raw_dept,
            raw_priority,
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
