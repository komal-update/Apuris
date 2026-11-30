"""A small, deterministic ticket dataset with known issues, departments and noise."""

import random

from apuris_ml.pipeline import TicketRecord

# (department, subjects, bodies). Departments are deliberately not 100% pure: 20% of
# each issue's tickets are filed under the next department in the list.
ISSUES = [
    (
        "billing",
        ["Charged twice", "Double charge"],
        [
            "I was charged twice for my plan this month",
            "two payments were taken from my card today",
        ],
    ),
    (
        "billing",
        ["Refund request", "Want a refund"],
        [
            "please refund my renewal, I cancelled before it renewed",
            "refund the annual renewal I did not want",
        ],
    ),
    (
        "billing",
        ["Card declined", "Card won't save"],
        [
            "my new card is declined on the payment page",
            "the card details page reloads and won't save the card",
        ],
    ),
    (
        "billing",
        ["Need an invoice", "Invoice request"],
        [
            "send me a tax invoice with my company address",
            "where do I download invoices for my payments",
        ],
    ),
    (
        "accounts",
        ["Password reset broken", "Can't log in"],
        [
            "the password reset link has expired every time",
            "after resetting my password the login still fails",
        ],
    ),
    (
        "accounts",
        ["Account hacked", "Email changed"],
        [
            "someone changed the email on my account without asking",
            "my account was taken over and the password changed",
        ],
    ),
    (
        "accounts",
        ["Delete my account", "Close account"],
        [
            "please delete my account and all my personal data",
            "how do I close my account permanently",
        ],
    ),
    (
        "accounts",
        ["OTP not received", "No verification code"],
        [
            "the verification code never arrives by sms",
            "I never receive the one time password text message",
        ],
    ),
    (
        "devices",
        ["App crashes", "App keeps closing"],
        [
            "the app crashes on startup after the update",
            "the application closes itself whenever I open the library",
        ],
    ),
    (
        "devices",
        ["Downloads gone", "Offline songs missing"],
        [
            "my offline downloads disappeared from the phone",
            "downloaded songs no longer play without internet",
        ],
    ),
    (
        "devices",
        ["Battery drain", "Battery usage high"],
        [
            "the app drains my battery in the background",
            "battery usage is very high even when paused",
        ],
    ),
    (
        "devices",
        ["Car mode broken", "CarPlay not working"],
        ["carplay shows a black screen in my car", "android auto does not list the app any more"],
    ),
]
DEPARTMENTS = ["billing", "accounts", "devices"]


def dataset(per_issue: int = 50, vague: int = 12, seed: int = 7) -> list[TicketRecord]:
    rng = random.Random(seed)
    out: list[TicketRecord] = []
    for index, (dept, subjects, bodies) in enumerate(ISSUES):
        for i in range(per_issue):
            filed = dept
            if i % 5 == 0:  # 20% misfiled
                filed = DEPARTMENTS[(DEPARTMENTS.index(dept) + 1) % len(DEPARTMENTS)]
            body = rng.choice(bodies)
            if rng.random() < 0.3:
                body += f". Ref ORD-{rng.randrange(10**6):06d}"
            out.append(
                TicketRecord(
                    id=f"t{index}-{i}",
                    subject=rng.choice(subjects),
                    body=body,
                    department_id=filed,
                    priority="P2" if i % 3 == 0 else "P3",
                    resolved=i % 2 == 0,
                )
            )
    for i in range(vague):
        # Made-up words: nothing in common with the issues or with each other.
        words = [
            "".join(rng.choice("bcdfghjklmnpqrstvwxz") + rng.choice("aeiou") for _ in range(3))
            for _ in range(5)
        ]
        out.append(TicketRecord(id=f"v{i}", subject=None, body=" ".join(words)))
    out.append(TicketRecord(id="empty", subject="", body="hi"))
    return out
