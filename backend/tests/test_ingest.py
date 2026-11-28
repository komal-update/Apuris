"""Unit tests for file reading, mapping suggestions and row validation."""

from datetime import UTC, datetime

import pytest
from openpyxl import Workbook

from app.services import ingest


def write(tmp_path, name, data: bytes):
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_suggest_mapping_from_common_headers():
    headers = [
        "Ticket ID",
        "Subject",
        "Description",
        "Team",
        "Priority",
        "Created",
        "Resolved",
        "Channel",
        "Agent",
    ]
    assert ingest.suggest_mapping(headers) == {
        "Ticket ID": "external_id",
        "Subject": "title",
        "Description": "text",
        "Team": "department",
        "Priority": "priority",
        "Created": "created_at",
        "Resolved": "resolved_at",
        "Channel": "channel",
        "Agent": "ignore",
    }


def test_suggest_mapping_uses_each_target_once_and_partial_matches():
    mapping = ingest.suggest_mapping(["created_date", "Date Opened", "Issue summary", "Body text"])
    assert list(mapping.values()).count("created_at") == 1
    assert mapping["Issue summary"] == "title"
    assert mapping["Body text"] == "text"


def test_validate_mapping():
    headers = ["a", "b", "c"]
    assert ingest.validate_mapping(headers, {"a": "text", "b": "created_at"}) == []
    problems = ingest.validate_mapping(headers, {"a": "text", "b": "text", "z": "bogus"})
    assert any("Unknown columns" in p for p in problems)
    assert any("Unknown fields" in p for p in problems)
    assert any("once" in p for p in problems)
    assert any("Created time" in p for p in problems)


@pytest.mark.parametrize(
    ("data", "delimiter", "encoding"),
    [
        (b"Subject,Body,Created\nHi,There,2024-01-01\n", ",", "utf-8"),
        (b"Subject;Body;Created\nHi;There;2024-01-01\n", ";", "utf-8"),
        (b"Subject\tBody\tCreated\nHi\tThere\t2024-01-01\n", "\t", "utf-8"),
        (b"\xef\xbb\xbfSubject,Body,Created\nHi,There,2024-01-01\n", ",", "utf-8-sig"),
        (
            "Subject,Body,Created\nCaf\xe9,Cr\xe8me br\xfbl\xe9e,2024-01-01\n".encode("cp1252"),
            ",",
            None,
        ),
    ],
)
def test_profile_csv_sniffs_delimiter_and_encoding(tmp_path, data, delimiter, encoding):
    result = ingest.profile(write(tmp_path, "t.csv", data), "csv")
    assert result["delimiter"] == delimiter
    if encoding:
        assert result["encoding"] == encoding
    assert result["row_count"] == 1
    assert [c["name"] for c in result["columns"]] == ["Subject", "Body", "Created"]
    assert result["sample_rows"][0][0] in ("Hi", "Café")


def test_profile_samples_twenty_rows_and_three_examples(tmp_path):
    lines = ["Subject,Body,Created"] + [f"S{i},B{i % 2},2024-01-0{1 + i % 9}" for i in range(50)]
    lines.insert(10, ",,")  # blank rows are skipped
    result = ingest.profile(write(tmp_path, "t.csv", "\n".join(lines).encode()), "csv")
    assert result["row_count"] == 50
    assert len(result["sample_rows"]) == 20
    examples = {c["name"]: c["examples"] for c in result["columns"]}
    assert examples["Subject"] == ["S0", "S1", "S2"]
    assert examples["Body"] == ["B0", "B1"]


def test_profile_handles_quoted_newlines_and_duplicate_headers(tmp_path):
    data = b'Body,Body,\n"line one\nline two",x,y\n'
    result = ingest.profile(write(tmp_path, "t.csv", data), "csv")
    assert result["row_count"] == 1
    assert [c["name"] for c in result["columns"]] == ["Body", "Body (2)", "Column 3"]


@pytest.mark.parametrize(
    ("data", "message"),
    [(b"", "empty"), (b"Subject,Body\n", "no tickets")],
)
def test_profile_errors(tmp_path, data, message):
    with pytest.raises(ingest.IngestError, match=message):
        ingest.profile(write(tmp_path, "t.csv", data), "csv")


def test_profile_xlsx(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.append(["Subject", "Description", "Created"])
    ws.append(["Login", "Can't log in", datetime(2024, 5, 1, 10, 30)])
    ws.append([None, None, None])
    path = tmp_path / "t.xlsx"
    wb.save(path)
    result = ingest.profile(path, "xlsx")
    assert result["file_type"] == "xlsx"
    assert result["row_count"] == 1
    assert result["sample_rows"][0] == ["Login", "Can't log in", "2024-05-01 10:30"]


def test_bad_xlsx(tmp_path):
    with pytest.raises(ingest.IngestError, match="readable"):
        ingest.profile(write(tmp_path, "t.xlsx", b"not a zip"), "xlsx")


def test_file_type_for():
    assert ingest.file_type_for("A.CSV") == "csv"
    assert ingest.file_type_for("x.xlsx") == "xlsx"
    with pytest.raises(ingest.IngestError):
        ingest.file_type_for("x.xls")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("P1", "P1"),
        ("urgent", "P1"),
        ("High", "P2"),
        ("sev-3", "P3"),
        (" low ", "P4"),
        (2, "P2"),
        ("ASAP", None),
        (None, None),
    ],
)
def test_normalise_priority(value, expected):
    assert ingest.normalise_priority(value) == expected


def test_date_parser_formats_and_day_first_detection():
    parser = ingest.DateParser(["13/04/2024 10:00", "01/02/2024 09:00"])
    assert parser.parse("01/02/2024 09:00") == datetime(2024, 2, 1, 9, 0, tzinfo=UTC)
    us = ingest.DateParser(["04/13/2024", "02/01/2024"])
    assert us.parse("02/01/2024") == datetime(2024, 2, 1, tzinfo=UTC)
    assert parser.parse("2024-03-05T10:00:00Z") == datetime(2024, 3, 5, 10, tzinfo=UTC)
    assert parser.parse("5 Mar 2024") == datetime(2024, 3, 5, tzinfo=UTC)
    assert parser.parse(datetime(2024, 1, 1)) == datetime(2024, 1, 1, tzinfo=UTC)
    for bad in ("yesterday", "31/31/2024", "", None, "1850-01-01"):
        assert parser.parse(bad) is None


def test_row_validator_counts_everything():
    headers = ["Subject", "Body", "Team", "Priority", "Created", "Resolved"]
    mapping = {
        "Subject": "title",
        "Body": "text",
        "Team": "department",
        "Priority": "priority",
        "Created": "created_at",
        "Resolved": "resolved_at",
    }
    rows = [
        ["A", "body a", "Billing", "P1", "2024-01-01 10:00", "2024-01-01 12:00"],
        ["A", "body a", "billing ", "P1", "2024-01-01 10:00", ""],  # duplicate
        ["B", "", "Billing", "P2", "2024-01-02", ""],  # empty text
        ["C", "body c", "Playback", "ASAP", "never", ""],  # bad date
        ["D", "body d", "Playback", "ASAP", "2024-01-03", "garbage"],  # bad resolved date
        ["E", "body e", "  Billing  ", "whenever", "2024-01-04", ""],
    ]
    validator = ingest.RowValidator(headers, mapping, {})
    out = list(validator.run(rows))
    tickets = [o for o in out if isinstance(o, dict)]
    rejected = [o for o in out if isinstance(o, ingest.Rejected)]
    assert len(tickets) == 2
    assert [r.reason for r in rejected] == [
        "duplicate",
        "empty_text",
        "unparseable_date",
        "unparseable_date",
    ]
    assert rejected[0].row_number == 2
    report = validator.report.as_dict()
    assert report["rows_total"] == 6
    assert report["rows_imported"] == 2
    assert report["empty_text"] == 1
    assert report["unparseable_dates"] == 2
    assert report["duplicates"] == 1
    assert report["unknown_priority"] == {"count": 1, "values": {"whenever": 1}}
    assert report["departments"] == [{"value": "Billing", "count": 2}]
    assert tickets[0]["resolved_at"] == datetime(2024, 1, 1, 12, tzinfo=UTC)


def test_tunewave_generator_is_deterministic(tmp_path):
    from app.seed import tunewave

    a = tunewave.generate(tmp_path / "a.csv", rows=300, seed=7).read_bytes()
    b = tunewave.generate(tmp_path / "b.csv", rows=300, seed=7).read_bytes()
    assert a == b
    result = ingest.profile(tmp_path / "a.csv", "csv")
    assert result["row_count"] == 300
    assert set(result["suggested_mapping"].values()) >= {"text", "created_at", "department"}


def test_csv_bytes_helper():
    assert ingest.csv_bytes([["a", "b,c"]]) == b'a,"b,c"\r\n'


def test_legacy_encoding_after_a_long_ascii_start_is_detected(tmp_path):
    ascii_rows = "".join(f"Ticket {i},Plain ascii text,2024-01-01\n" for i in range(12_000))
    text = "Subject,Body,Created\n" + ascii_rows + "Café,José refund,2024-01-02\n"
    data = text.encode("cp1252")
    assert len(data) > 256 * 1024
    path = write(tmp_path, "t.csv", data)
    assert ingest.detect_encoding(path) != "utf-8"
    last = list(ingest.open_table(path, "csv").rows)[-1]
    assert last[:2] == ["Café", "José refund"]


def test_small_file_with_a_bad_byte_at_the_end_is_not_utf8(tmp_path):
    path = write(tmp_path, "t.csv", "Subject,Body\nHi,José".encode("cp1252"))
    assert ingest.detect_encoding(path) != "utf-8"
    assert list(ingest.open_table(path, "csv").rows)[-1] == ["Hi", "José"]


def test_utf8_with_a_character_split_across_chunks(tmp_path):
    body = "x" * (256 * 1024 - 6) + "é"  # é straddles the first chunk boundary
    path = write(tmp_path, "t.csv", f"Body\n{body}\n".encode())
    assert ingest.detect_encoding(path) == "utf-8"


def test_rejected_row_numbers_count_blank_rows(tmp_path):
    data = b"Body,Created\nfirst,2024-01-01\n,\n\nsecond,2024-01-02\n,2024-01-03\n"
    opened = ingest.open_table(write(tmp_path, "t.csv", data), "csv")
    validator = ingest.RowValidator(opened.headers, {"Body": "text", "Created": "created_at"}, {})
    out = list(validator.run(opened.rows))
    rejected = [o for o in out if isinstance(o, ingest.Rejected)]
    assert [r.row_number for r in rejected] == [5]  # blank rows 2 and 3 still counted
    assert validator.report.rows_total == 3
    assert ingest.profile(write(tmp_path, "u.csv", data), "csv")["row_count"] == 3
