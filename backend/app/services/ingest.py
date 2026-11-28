"""Reading and validating uploaded ticket files (CSV or XLSX). Pure functions: no
database or storage access, so they are easy to test and reuse."""

import codecs
import csv
import hashlib
import io
import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from charset_normalizer import from_bytes

FileType = Literal["csv", "xlsx"]
Target = Literal[
    "title",
    "text",
    "department",
    "priority",
    "created_at",
    "resolved_at",
    "channel",
    "external_id",
    "ignore",
]
TARGETS: tuple[Target, ...] = (
    "title",
    "text",
    "department",
    "priority",
    "created_at",
    "resolved_at",
    "channel",
    "external_id",
    "ignore",
)
REQUIRED_TARGETS: tuple[Target, ...] = ("text", "created_at")
REJECT_REASONS = ("empty_text", "unparseable_date", "duplicate")
SAMPLE_ROWS = 20
EXAMPLES_PER_COLUMN = 3
MAX_ROWS = 1_000_000

# Header synonyms for auto-suggesting a mapping, most specific first. Headers are
# normalised to lowercase words before matching.
SYNONYMS: dict[Target, tuple[str, ...]] = {
    "external_id": (
        "ticket id",
        "ticket number",
        "ticket no",
        "external id",
        "case id",
        "id",
        "reference",
        "ref",
        "number",
        "key",
    ),
    "title": ("ticket title", "subject", "title", "summary", "headline", "issue"),
    "text": (
        "ticket text",
        "description",
        "body",
        "message",
        "content",
        "text",
        "details",
        "comment",
        "problem",
        "question",
    ),
    "department": (
        "department",
        "dept",
        "team",
        "queue",
        "group",
        "assigned group",
        "assignment group",
        "category",
    ),
    "priority": ("priority", "severity", "urgency", "sev"),
    "created_at": (
        "created time",
        "created at",
        "created",
        "opened at",
        "opened",
        "date opened",
        "submitted",
        "created date",
        "date",
        "timestamp",
        "reported",
    ),
    "resolved_at": (
        "resolved time",
        "resolved at",
        "resolved",
        "closed at",
        "closed",
        "solved at",
        "solved",
        "resolution time",
        "date closed",
    ),
    "channel": ("channel", "source", "via", "medium", "origin"),
}

PRIORITY_WORDS = {
    "p1": "P1",
    "1": "P1",
    "urgent": "P1",
    "critical": "P1",
    "highest": "P1",
    "blocker": "P1",
    "sev1": "P1",
    "p2": "P2",
    "2": "P2",
    "high": "P2",
    "major": "P2",
    "sev2": "P2",
    "p3": "P3",
    "3": "P3",
    "medium": "P3",
    "normal": "P3",
    "moderate": "P3",
    "sev3": "P3",
    "p4": "P4",
    "4": "P4",
    "low": "P4",
    "lowest": "P4",
    "minor": "P4",
    "trivial": "P4",
    "sev4": "P4",
}

DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d-%m-%Y",
    "%d.%m.%Y %H:%M",
    "%d.%m.%Y",
    "%d %b %Y %H:%M",
    "%d %b %Y",
    "%b %d, %Y %H:%M",
    "%b %d, %Y",
    "%d/%m/%Y %I:%M %p",
    "%m/%d/%Y %I:%M %p",
)

csv.field_size_limit(16 * 1024 * 1024)


class IngestError(Exception):
    """The file can't be read. The message is shown to the user."""


def file_type_for(name: str) -> FileType:
    suffix = Path(name).suffix.lower()
    if suffix == ".csv":
        return "csv"
    if suffix == ".xlsx":
        return "xlsx"
    raise IngestError("Upload a .csv or .xlsx file.")


def _words(header: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", header.lower()).split())


def suggest_mapping(headers: list[str]) -> dict[str, Target]:
    """Guess a target for each column from its header. Each target is used once."""
    normalised = {h: _words(h) for h in headers}
    mapping: dict[str, Target] = dict.fromkeys(headers, "ignore")
    taken: set[Target] = set()
    # Pass 1: exact synonym matches. Pass 2: header contains a synonym as whole words.
    for exact in (True, False):
        for target, synonyms in SYNONYMS.items():
            if target in taken:
                continue
            for synonym in synonyms:
                match = next(
                    (
                        h
                        for h, words in normalised.items()
                        if mapping[h] == "ignore"
                        and (
                            words == synonym
                            if exact
                            else re.search(rf"\b{re.escape(synonym)}\b", words) is not None
                        )
                    ),
                    None,
                )
                if match is not None:
                    mapping[match] = target
                    taken.add(target)
                    break
    return mapping


def validate_mapping(headers: list[str], mapping: dict[str, str]) -> list[str]:
    """Return problems with a proposed mapping (empty when it's usable)."""
    problems = []
    unknown_columns = sorted(set(mapping) - set(headers))
    if unknown_columns:
        problems.append(f"Unknown columns: {', '.join(unknown_columns)}.")
    bad_targets = sorted({t for t in mapping.values() if t not in TARGETS})
    if bad_targets:
        problems.append(f"Unknown fields: {', '.join(bad_targets)}.")
    used = Counter(t for t in mapping.values() if t != "ignore")
    twice = sorted(t for t, n in used.items() if n > 1)
    if twice:
        problems.append(f"Each field can be used once: {', '.join(twice)}.")
    labels = {"text": "Ticket text", "created_at": "Created time"}
    for required in REQUIRED_TARGETS:
        if required not in used:
            problems.append(f"Map a column to {labels[required]}.")
    return problems


# --- Reading files ------------------------------------------------------------------------


_CHUNK = 256 * 1024


def detect_encoding(path: Path) -> str:
    """The file's text encoding, checked against the whole file, not just its start.

    UTF-8 is confirmed by decoding every byte (incrementally, so a character split
    between chunks is fine). Otherwise charset detection runs on the start of the file
    plus the chunk where UTF-8 first failed, so a legacy-encoded file whose first part
    is plain ASCII isn't mislabelled and silently mangled.
    """
    with path.open("rb") as fh:
        head = fh.read(_CHUNK)
        if head.startswith(b"\xef\xbb\xbf"):
            return "utf-8-sig"
        decoder = codecs.getincrementaldecoder("utf-8")()
        chunk = head
        while chunk:
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError:
                break
            chunk = fh.read(_CHUNK)
        else:
            try:
                decoder.decode(b"", final=True)
                return "utf-8"
            except UnicodeDecodeError:
                pass
    sample = head if chunk is head else head + chunk
    best = from_bytes(sample).best()
    if best is None or best.encoding.replace("_", "-").lower() in ("utf-8", "utf8", "ascii"):
        return "cp1252"
    return best.encoding


def sniff_delimiter(text: str) -> str:
    try:
        return csv.Sniffer().sniff(text, delimiters=",;\t|").delimiter
    except csv.Error:
        counts = {d: text.count(d) for d in ",;\t|"}
        return max(counts, key=lambda d: counts[d]) if any(counts.values()) else ","


def is_blank(row: list[Any]) -> bool:
    return not any(cell is not None and str(cell).strip() for cell in row)


def _unique_headers(raw: list[Any]) -> list[str]:
    headers: list[str] = []
    seen: Counter[str] = Counter()
    for index, value in enumerate(raw):
        name = str(value).strip() if value is not None else ""
        name = name or f"Column {index + 1}"
        seen[name] += 1
        headers.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return headers


@dataclass
class OpenedFile:
    headers: list[str]
    rows: Iterator[list[Any]]
    encoding: str | None = None
    delimiter: str | None = None


def open_table(path: Path, file_type: FileType) -> OpenedFile:
    """Headers plus a lazy iterator of data rows (lists aligned to the headers)."""
    if file_type == "xlsx":
        return _open_xlsx(path)
    return _open_csv(path)


def _open_csv(path: Path) -> OpenedFile:
    with path.open("rb") as raw:
        sample = raw.read(_CHUNK)
    if not sample.strip():
        raise IngestError("The file is empty.")
    encoding = detect_encoding(path)
    text_sample = sample.decode(encoding, errors="replace")
    delimiter = sniff_delimiter(text_sample[: 64 * 1024])

    def rows() -> Iterator[list[Any]]:
        with path.open(encoding=encoding, errors="replace", newline="") as fh:
            reader = csv.reader(fh, delimiter=delimiter)
            next(reader, None)
            # Blank rows are kept (and skipped by the consumers) so row numbers match
            # the file.
            yield from reader

    with path.open(encoding=encoding, errors="replace", newline="") as text_fh:
        header_row = next(csv.reader(text_fh, delimiter=delimiter), [])
    return OpenedFile(_unique_headers(header_row), rows(), encoding, delimiter)


def _open_xlsx(path: Path) -> OpenedFile:
    from zipfile import BadZipFile

    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except (InvalidFileException, BadZipFile, KeyError, OSError, ValueError) as exc:
        raise IngestError("This isn't a readable .xlsx workbook.") from exc
    sheet = workbook.worksheets[0]
    iterator = sheet.iter_rows(values_only=True)
    header_row = next(iterator, None)
    if header_row is None:
        workbook.close()
        raise IngestError("The first sheet is empty.")

    def rows() -> Iterator[list[Any]]:
        try:
            for row in iterator:
                yield list(row)
        finally:
            workbook.close()

    return OpenedFile(_unique_headers(list(header_row)), rows())


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="minutes")
    return str(value).strip()


def profile(path: Path, file_type: FileType) -> dict[str, Any]:
    """Headers, examples, a sample, a row count and a suggested mapping."""
    opened = open_table(path, file_type)
    if not opened.headers:
        raise IngestError("The file has no header row.")
    sample: list[list[str]] = []
    examples: dict[str, list[str]] = {h: [] for h in opened.headers}
    count = 0
    for row in opened.rows:
        if is_blank(row):
            continue
        count += 1
        if count > MAX_ROWS:
            raise IngestError(f"The file has more than {MAX_ROWS:,} rows.")
        cells = [_display(row[i] if i < len(row) else None) for i in range(len(opened.headers))]
        if len(sample) < SAMPLE_ROWS:
            sample.append(cells)
        for header, cell in zip(opened.headers, cells, strict=True):
            bucket = examples[header]
            if cell and len(bucket) < EXAMPLES_PER_COLUMN and cell not in bucket:
                bucket.append(cell[:200])
    if count == 0:
        raise IngestError("The file has a header row but no tickets.")
    return {
        "file_type": file_type,
        "encoding": opened.encoding,
        "delimiter": opened.delimiter,
        "row_count": count,
        "columns": [{"name": h, "examples": examples[h]} for h in opened.headers],
        "sample_rows": sample,
        "suggested_mapping": suggest_mapping(opened.headers),
    }


# --- Normalising values -------------------------------------------------------------------


def normalise_priority(value: Any) -> str | None:
    if value is None:
        return None
    key = re.sub(r"[\s_-]+", "", str(value).strip().lower())
    return PRIORITY_WORDS.get(key)


def normalise_department(value: str) -> str:
    """Key used to match raw department values to aliases: trimmed, single-spaced, casefolded."""
    return " ".join(value.split()).casefold()


class DateParser:
    """Parses one column's dates. Picks the format that fits a sample best, so ambiguous
    values like 03/04/2025 are read consistently within a file."""

    def __init__(self, sample: Iterable[Any] = ()) -> None:
        self.preferred: list[str] = list(DATE_FORMATS)
        strings = [v.strip() for v in sample if isinstance(v, str) and v.strip()][:500]
        if strings:
            scores = {
                fmt: sum(self._try(fmt, s) is not None for s in strings) for fmt in DATE_FORMATS
            }
            self.preferred.sort(key=lambda fmt: -scores[fmt])

    @staticmethod
    def _try(fmt: str, value: str) -> datetime | None:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            return None

    def parse(self, value: Any) -> datetime | None:
        """A timezone-aware datetime, or None if the value isn't a date. Naive values are
        taken as UTC."""
        if isinstance(value, datetime):
            parsed: datetime | None = value
        elif value is None or not str(value).strip():
            return None
        else:
            text = str(value).strip()
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                parsed = None
                for fmt in self.preferred:
                    parsed = self._try(fmt, text)
                    if parsed is not None:
                        break
        if parsed is None or not (1990 <= parsed.year <= 2100):
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# --- Validating rows ----------------------------------------------------------------------


@dataclass
class Rejected:
    # 1-based data row in the file, blank rows counted: the spreadsheet row is this + 1
    # (for the header).
    row_number: int
    reason: str
    cells: list[str]


@dataclass
class ImportReport:
    rows_total: int = 0
    rows_imported: int = 0
    rejected: Counter[str] = field(default_factory=Counter)
    unknown_priority: Counter[str] = field(default_factory=Counter)
    departments: Counter[str] = field(default_factory=Counter)
    department_labels: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows_total": self.rows_total,
            "rows_imported": self.rows_imported,
            "rows_rejected": sum(self.rejected.values()),
            "empty_text": self.rejected["empty_text"],
            "unparseable_dates": self.rejected["unparseable_date"],
            "duplicates": self.rejected["duplicate"],
            "unknown_priority": {
                "count": sum(self.unknown_priority.values()),
                "values": dict(self.unknown_priority.most_common(50)),
            },
            "departments": [
                {"value": self.department_labels[key], "count": count}
                for key, count in self.departments.most_common()
            ],
        }


def _cell(row: list[Any], index: int | None) -> Any:
    if index is None or index >= len(row):
        return None
    return row[index]


def _text(value: Any, limit: int | None = None) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if not text:
        return None
    return text[:limit] if limit else text


class RowValidator:
    def __init__(
        self, headers: list[str], mapping: dict[str, str], date_sample: dict[str, list[Any]]
    ) -> None:
        self.headers = headers
        by_target = {
            target: headers.index(col) for col, target in mapping.items() if target != "ignore"
        }
        self.idx = by_target
        self.created = DateParser(date_sample.get("created_at", ()))
        self.resolved = DateParser(date_sample.get("resolved_at", ()))
        self.report = ImportReport()
        self._seen: set[bytes] = set()

    def run(self, rows: Iterable[list[Any]]) -> Iterator[dict[str, Any] | Rejected]:
        idx = self.idx
        # Number every row, blank ones included, so rejected-row numbers match the file.
        for number, row in enumerate(rows, start=1):
            if is_blank(row):
                continue
            self.report.rows_total += 1

            def reject(reason: str, row: list[Any] = row, number: int = number) -> Rejected:
                self.report.rejected[reason] += 1
                return Rejected(number, reason, [_display(c) for c in row])

            body = _text(_cell(row, idx.get("text")))
            if body is None:
                yield reject("empty_text")
                continue
            opened = self.created.parse(_cell(row, idx.get("created_at")))
            raw_resolved = _cell(row, idx.get("resolved_at"))
            resolved = self.resolved.parse(raw_resolved)
            if opened is None or (resolved is None and _text(raw_resolved) is not None):
                yield reject("unparseable_date")
                continue
            subject = _text(_cell(row, idx.get("title")))
            digest = hashlib.blake2b(
                f"{(subject or '').casefold()}\x1f{body}\x1f{opened.isoformat()}".encode(),
                digest_size=16,
            ).digest()
            if digest in self._seen:
                yield reject("duplicate")
                continue
            self._seen.add(digest)

            raw_priority = _cell(row, idx.get("priority"))
            priority = normalise_priority(raw_priority)
            if priority is None and _text(raw_priority) is not None:
                self.report.unknown_priority[str(_text(raw_priority))[:60]] += 1
            raw_department = _text(_cell(row, idx.get("department")), 200)
            key = normalise_department(raw_department) if raw_department else None
            if raw_department and key:
                self.report.departments[key] += 1
                self.report.department_labels.setdefault(key, " ".join(raw_department.split()))

            self.report.rows_imported += 1
            yield {
                "external_id": _text(_cell(row, idx.get("external_id")), 200),
                "subject": subject,
                "body": body,
                "raw_department": raw_department,
                "department_key": key,
                "priority": priority,
                "channel": _text(_cell(row, idx.get("channel")), 60),
                "opened_at": opened,
                "resolved_at": resolved,
            }


def rejected_csv_header(headers: list[str]) -> list[str]:
    return ["row_number", "reason", *headers]


def write_rejected(writer: Any, item: Rejected) -> None:
    writer.writerow([item.row_number, item.reason, *item.cells])


def csv_bytes(rows: Iterable[list[Any]]) -> bytes:
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return buffer.getvalue().encode()
