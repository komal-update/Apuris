from apuris_ml.text import clean_ticket, is_near_empty, redact, strip_reply_noise


def test_redacts_contact_details_and_ids():
    text = (
        "Mail me at priya.k+tw@example.co.in or call +91 98765 43210. "
        "Order TW-123456, ref #99887766, card 4111 1111 1111 1111, see https://x.test/a?b=1"
    )
    out = redact(text)
    for leaked in ["priya", "98765", "TW-123456", "99887766", "4111", "x.test"]:
        assert leaked not in out
    assert "[email]" in out
    assert "[phone]" in out
    assert "[id]" in out
    assert "[url]" in out
    assert "[number]" in out


def test_redact_keeps_ordinary_numbers():
    assert redact("Songs stop after 30 seconds, 400 songs gone in 2024") == (
        "Songs stop after 30 seconds, 400 songs gone in 2024"
    )


def test_redact_handles_empty():
    assert redact("") == ""


def test_strips_quoted_replies_signatures_and_greetings():
    body = (
        "Hi team, my downloads vanished.\n\nThanks,\nPriya\n+91 98123 45678\n\n"
        "On Mon, 3 Jun 2024 at 10:12, Support <s@x.test> wrote:\n> Please send details"
    )
    assert strip_reply_noise(body).strip() == "my downloads vanished."
    assert strip_reply_noise("Hello, it crashes.\nSent from my iPhone").strip() == "it crashes."
    assert "Original" not in strip_reply_noise("Broken.\n-----Original Message-----\nFrom: x")


def test_clean_ticket_joins_subject_and_body():
    assert clean_ticket("App crash", "Hi, it crashes on start.\n--\nTom") == (
        "App crash. it crashes on start"
    )
    assert clean_ticket(None, "  ") == ""


def test_near_empty():
    assert is_near_empty("hi")
    assert is_near_empty("[email] [phone] ok")
    assert not is_near_empty("the app crashes")
