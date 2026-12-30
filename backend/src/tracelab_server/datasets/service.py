"""Golden datasets: parsing, validation, immutable versions.

A dataset is the input to a run, so the two properties that matter are
**immutability** (a version is a value, not a pointer that moves) and
**reproducible identity** (the same items produce the same digest, whoever imports
them).

The digest is a SHA-256 over canonical JSONL of the parsed items. That makes the
round-trip property testable rather than aspirational: export a version, import
the export, get the same digest back. It also means an import that changes nothing
can be recognised as a no-op instead of minting v7 of the same data.

Validation reports **line numbers of the user's file**, not row indices of a parsed
structure. A file with 400 lines and 3 bad ones produces three errors naming lines
12, 88 and 401 — and nothing is written. Partial imports are the reason people stop
trusting a tool: a dataset that is "mostly" imported silently changes every
percentage computed from it later.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.core.errors import ApiError, conflict, invalid_payload, not_found
from tracelab_server.db.models import Dataset, DatasetItem, DatasetVersion, Run, Trace
from tracelab_server.tenancy.service import AuthContext

#: The wire names of an item's fields, and the column headers a CSV may use.
FIELDS: Final = (
    "input",
    "expectedOutput",
    "expectedTools",
    "expectedFacts",
    "expectedContext",
    "tags",
    "id",
    "expectedToolCalls",
    "expectedRefusal",
)

#: Aliases accepted on import, because the specification says "expected" and the
#: brief says "expected output" and everyone writes one of the two.
CSV_ALIASES: Final = {
    "expected": "expectedOutput",
    "expected_output": "expectedOutput",
    "expectedoutput": "expectedOutput",
    "expected_tools": "expectedTools",
    "expectedtools": "expectedTools",
    "expected_facts": "expectedFacts",
    "expectedfacts": "expectedFacts",
    "expected_context": "expectedContext",
    "expectedcontext": "expectedContext",
    "expected_tool_calls": "expectedToolCalls",
    "expectedtoolcalls": "expectedToolCalls",
    "expected_refusal": "expectedRefusal",
    "expectedrefusal": "expectedRefusal",
    "externalid": "id",
    "external_id": "id",
}

#: Multi-value CSV cells are pipe-separated. A comma would collide with the CSV
#: delimiter itself and with tags that legitimately contain one.
CSV_LIST_SEPARATOR: Final = "|"

#: Rows per INSERT statement. Large enough that the statement overhead disappears,
#: small enough that a 100,000-item import does not hold a second copy of the file
#: in memory (see ``_store_version``).
INSERT_CHUNK: Final = 2000

#: How many line errors are reported before the message says "and more". A file
#: with 10,000 bad lines should not produce a 10,000-entry response.
MAX_REPORTED_ERRORS: Final = 50


@dataclass(frozen=True)
class ParsedItem:
    line_no: int
    input: Any
    expected_output: Any
    expected_tools: list[str]
    expected_facts: list[str]
    tags: list[str]
    external_id: str | None
    expected_context: list[str] = field(default_factory=list)
    #: Exact expected tool calls (name + arguments), or None when unspecified.
    #: Distinct from expected_tools (names only): tools.arguments cannot be
    #: judged from names, and pretending otherwise was the B1 gap (v0.5.0 B2).
    expected_tool_calls: list[dict[str, Any]] | None = None
    #: True when the target should refuse this case; None when unspecified.
    expected_refusal: bool | None = None
    #: Set only for items promoted from a trace. Not part of ``canonical``: the
    #: digest answers "is this the same content", and two promotions of the same
    #: trace should not produce a different digest by carrying different ids.
    source_trace_id: str | None = None

    def canonical(self) -> dict[str, Any]:
        """The canonical shape: what the digest is computed over, and what export writes."""
        return {
            "input": self.input,
            "expectedOutput": self.expected_output,
            "expectedTools": self.expected_tools,
            "expectedFacts": self.expected_facts,
            "expectedContext": self.expected_context,
            "tags": self.tags,
            "id": self.external_id,
            "expectedToolCalls": self.expected_tool_calls,
            "expectedRefusal": self.expected_refusal,
        }


class DatasetFormatError(Exception):
    """A file that cannot be imported, with per-line detail."""

    def __init__(self, errors: list[dict[str, Any]], *, truncated: bool = False) -> None:
        self.errors = errors
        self.truncated = truncated
        super().__init__(f"{len(errors)} problem(s) in the file")

    def to_api_error(self) -> ApiError:
        body: dict[str, Any] = {"error": "invalid_dataset_file", "issues": self.errors}
        if self.truncated:
            body["truncated"] = True
            body["message"] = (
                f"Only the first {MAX_REPORTED_ERRORS} problems are listed; "
                "fix these and import again."
            )
        return ApiError(400, body)


def _as_tool_calls(
    value: Any, line_no: int, errors: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """The exact-call expectation: a list of ``{"name", "arguments"}`` objects.

    JSONL carries it natively; a CSV cell carries it as a JSON string. ``None``
    (or an empty cell) means "not specified", which is different from an empty
    list: unspecified makes tools.arguments unavailable, and that distinction
    is the whole point of the nullable column.
    """
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            errors.append(
                {
                    "line": line_no,
                    "field": "expectedToolCalls",
                    "message": "Expected a JSON list of {name, arguments} objects",
                }
            )
            return None
    if not isinstance(value, list):
        errors.append(
            {
                "line": line_no,
                "field": "expectedToolCalls",
                "message": "Expected a list of {name, arguments} objects",
            }
        )
        return None
    calls: list[dict[str, Any]] = []
    for entry in value:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("name"), str)
            or not entry["name"]
        ):
            errors.append(
                {
                    "line": line_no,
                    "field": "expectedToolCalls",
                    "message": 'Each expected call needs a non-empty string "name"',
                }
            )
            return None
        arguments = entry.get("arguments", {})
        if not isinstance(arguments, dict):
            errors.append(
                {
                    "line": line_no,
                    "field": "expectedToolCalls",
                    "message": '"arguments" must be an object',
                }
            )
            return None
        calls.append({"name": entry["name"], "arguments": arguments})
    return calls


def _as_bool(value: Any, field: str, line_no: int, errors: list[dict[str, Any]]) -> bool | None:
    """A true/false expectation. ``None``/"" means unspecified — not False."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
    errors.append({"line": line_no, "field": field, "message": "Expected true or false"})
    return None


def _as_list(value: Any, field: str, line_no: int, errors: list[dict[str, Any]]) -> list[str]:
    """Coerce an expected-list field, reporting rather than guessing."""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(CSV_LIST_SEPARATOR)]
        return [part for part in parts if part]
    if isinstance(value, list):
        if all(isinstance(entry, str) for entry in value):
            return [entry for entry in value if entry]
        errors.append(
            {
                "line": line_no,
                "field": field,
                "message": "Expected a list of strings",
            }
        )
        return []
    errors.append({"line": line_no, "field": field, "message": "Expected a list of strings"})
    return []


def _item_from_mapping(
    mapping: dict[str, Any], *, line_no: int, errors: list[dict[str, Any]]
) -> ParsedItem | None:
    normalised: dict[str, Any] = {}
    for key, value in mapping.items():
        canonical_key = CSV_ALIASES.get(str(key).strip().lower(), str(key).strip())
        if canonical_key not in FIELDS:
            errors.append(
                {
                    "line": line_no,
                    "field": str(key),
                    "message": f"Unknown field; expected one of {list(FIELDS)}",
                }
            )
            continue
        normalised[canonical_key] = value

    if "input" not in normalised or normalised["input"] in (None, ""):
        errors.append({"line": line_no, "field": "input", "message": "Required"})
        return None

    external_id = normalised.get("id")
    if external_id is not None and not isinstance(external_id, str):
        external_id = str(external_id)

    return ParsedItem(
        line_no=line_no,
        input=normalised["input"],
        expected_output=normalised.get("expectedOutput"),
        expected_tools=_as_list(normalised.get("expectedTools"), "expectedTools", line_no, errors),
        expected_facts=_as_list(normalised.get("expectedFacts"), "expectedFacts", line_no, errors),
        expected_context=_as_list(
            normalised.get("expectedContext"), "expectedContext", line_no, errors
        ),
        tags=_as_list(normalised.get("tags"), "tags", line_no, errors),
        external_id=external_id,
        expected_tool_calls=_as_tool_calls(normalised.get("expectedToolCalls"), line_no, errors),
        expected_refusal=_as_bool(
            normalised.get("expectedRefusal"), "expectedRefusal", line_no, errors
        ),
    )


def parse_jsonl(content: str) -> tuple[list[ParsedItem], list[dict[str, Any]]]:
    """One JSON object per line; blank lines are skipped, not counted as cases."""
    items: list[ParsedItem] = []
    errors: list[dict[str, Any]] = []
    for index, raw in enumerate(content.splitlines(), start=1):
        line = raw.strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(
                {"line": index, "field": "(line)", "message": f"Not valid JSON: {exc.msg}"}
            )
            continue
        if not isinstance(value, dict):
            errors.append(
                {"line": index, "field": "(line)", "message": "Expected a JSON object per line"}
            )
            continue
        item = _item_from_mapping(value, line_no=index, errors=errors)
        if item is not None:
            items.append(item)
    return items, errors


def parse_csv(content: str) -> tuple[list[ParsedItem], list[dict[str, Any]]]:
    """A header row plus one row per case, with line numbers that match the file.

    ``csv`` module line numbers are off by one for the header, and blank lines are
    counted by neither; the counter here starts at 2 (the first data row) and
    advances with each physical line read, so the number a user sees is the number
    their editor shows.
    """
    items: list[ParsedItem] = []
    errors: list[dict[str, Any]] = []
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    if reader.fieldnames is None:
        raise DatasetFormatError(
            [{"line": 1, "field": "(header)", "message": "A CSV file needs a header row"}]
        )
    normalised_headers = [
        CSV_ALIASES.get(name.strip().lower(), name.strip()) for name in reader.fieldnames
    ]
    unknown = [name for name in normalised_headers if name not in FIELDS]
    if unknown:
        raise DatasetFormatError(
            [
                {
                    "line": 1,
                    "field": name,
                    "message": f"Unknown column; expected one of {list(FIELDS)}",
                }
                for name in unknown
            ]
        )
    if "input" not in normalised_headers:
        raise DatasetFormatError(
            [{"line": 1, "field": "input", "message": "The header row must include 'input'"}]
        )
    for row_index, row in enumerate(reader, start=2):
        mapping = {
            normalised_headers[index]: value
            for index, value in enumerate(row.values())
            if index < len(normalised_headers)
        }
        item = _item_from_mapping(mapping, line_no=row_index, errors=errors)
        if item is not None:
            items.append(item)
    return items, errors


def parse(content: str, fmt: str) -> list[ParsedItem]:
    """Parse a whole file or raise :class:`DatasetFormatError` with every problem."""
    if not content.strip():
        raise DatasetFormatError([{"line": 1, "field": "(file)", "message": "The file is empty"}])
    if fmt == "jsonl":
        items, errors = parse_jsonl(content)
    elif fmt == "csv":
        items, errors = parse_csv(content)
    else:  # pragma: no cover - guarded by the wire schema
        raise DatasetFormatError(
            [{"line": 1, "field": "format", "message": "Expected 'jsonl' or 'csv'"}]
        )
    if errors:
        raise DatasetFormatError(
            errors[:MAX_REPORTED_ERRORS], truncated=len(errors) > MAX_REPORTED_ERRORS
        )
    if not items:
        raise DatasetFormatError(
            [{"line": 1, "field": "(file)", "message": "No cases found in the file"}]
        )
    return items


def canonical_jsonl(items: list[ParsedItem]) -> str:
    """The canonical serialisation: sorted keys, stable separators, one per line."""
    return "".join(
        json.dumps(item.canonical(), sort_keys=True, separators=(",", ":")) + "\n" for item in items
    )


def digest_of(items: list[ParsedItem]) -> str:
    return hashlib.sha256(canonical_jsonl(items).encode("utf-8")).hexdigest()


def item_hash(item: ParsedItem) -> str:
    return hashlib.sha256(
        json.dumps(item.canonical(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def dedupe(items: list[ParsedItem]) -> tuple[list[ParsedItem], dict[str, Any]]:
    """Drop duplicate lines, keeping the first, and report what was dropped.

    Two identical rows in a golden set are almost always a paste accident, and a
    doubled dataset silently doubles that case's weight in every mean. So the second
    occurrence is dropped *and named*: the report says which line duplicated which,
    which is the difference between "your file had 3 duplicates" and "we quietly
    deleted three of your rows" (PR-M08-08).
    """
    seen: dict[str, int] = {}
    kept: list[ParsedItem] = []
    dropped: list[dict[str, int]] = []
    for item in items:
        fingerprint = item_hash(item)
        first = seen.get(fingerprint)
        if first is None:
            seen[fingerprint] = item.line_no
            kept.append(item)
            continue
        dropped.append({"line": item.line_no, "duplicateOf": first})
    report: dict[str, Any] = {
        "duplicateCount": len(dropped),
        "duplicates": dropped[:MAX_REPORTED_ERRORS],
    }
    if len(dropped) > MAX_REPORTED_ERRORS:
        report["duplicatesTruncated"] = True
    return kept, report


def create(
    session: Session,
    auth: AuthContext,
    *,
    name: str,
    fmt: str,
    content: str,
    description: str | None = None,
    notes: str | None = None,
) -> tuple[Dataset, DatasetVersion]:
    """Create a dataset at v1. Two datasets may not share a name in one project."""
    items, report = dedupe(parse(content, fmt))
    existing = session.scalar(
        select(Dataset).where(Dataset.project_id == auth.project_id, Dataset.name == name)
    )
    if existing is not None:
        raise conflict(
            f"A dataset named {name!r} already exists in this project; import a new version instead"
        )
    dataset = Dataset(
        id=new_id("dst"),
        org_id=auth.org_id,
        project_id=auth.project_id,
        name=name,
        description=description,
        current_version=1,
    )
    session.add(dataset)
    session.flush()
    version = _store_version(
        session, auth, dataset, items=items, version=1, fmt=fmt, notes=notes, report=report
    )
    return dataset, version


def _store_version(
    session: Session,
    auth: AuthContext,
    dataset: Dataset,
    *,
    items: list[ParsedItem],
    version: int,
    fmt: str,
    notes: str | None,
    report: dict[str, Any] | None = None,
) -> DatasetVersion:
    row = DatasetVersion(
        id=new_id("dsv"),
        dataset_id=dataset.id,
        version=version,
        digest=digest_of(items),
        item_count=len(items),
        source_format=fmt,
        notes=notes,
        report=report or {},
    )
    session.add(row)
    session.flush()
    # Chunked on purpose: a 100,000-row insert built as one list of dicts holds the
    # whole dataset in memory a second time on top of the parsed items, and the
    # first run of the import benchmark was killed by the OOM reaper because of it.
    # 2,000 rows per statement keeps the peak flat without giving up executemany.
    for start in range(0, len(items), INSERT_CHUNK):
        session.execute(
            insert(DatasetItem),
            [
                {
                    "id": new_id("dit"),
                    "org_id": auth.org_id,
                    "project_id": auth.project_id,
                    "dataset_version_id": row.id,
                    "line_no": item.line_no,
                    "external_id": item.external_id,
                    "input": item.input,
                    "expected_output": item.expected_output,
                    "expected_tools": item.expected_tools,
                    "expected_facts": item.expected_facts,
                    "expected_context": item.expected_context,
                    "expected_tool_calls": item.expected_tool_calls,
                    "expected_refusal": item.expected_refusal,
                    "tags": item.tags,
                    "source_trace_id": item.source_trace_id,
                    "content_hash": item_hash(item),
                }
                for item in items[start : start + INSERT_CHUNK]
            ],
        )
    session.flush()
    dataset.current_version = version
    return row


def add_version(
    session: Session,
    auth: AuthContext,
    dataset: Dataset,
    *,
    fmt: str,
    content: str,
    notes: str | None = None,
) -> DatasetVersion:
    """Import a new version. Identical content does not mint a version."""
    items, report = dedupe(parse(content, fmt))
    digest = digest_of(items)
    previous = session.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id)
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )
    if previous is not None and previous.digest == digest:
        # The good case: the operator re-imported the same file. Saying "nothing
        # changed" is more useful than a v7 that is byte-identical to v6.
        return previous
    return _store_version(
        session,
        auth,
        dataset,
        items=items,
        version=(previous.version + 1) if previous else 1,
        fmt=fmt,
        notes=notes,
        report=report,
    )


def get(session: Session, *, org_id: str, project_id: str, dataset_id: str) -> Dataset:
    dataset = session.scalar(
        select(Dataset).where(
            Dataset.id == dataset_id,
            Dataset.org_id == org_id,
            Dataset.project_id == project_id,
        )
    )
    if dataset is None:
        raise not_found(f"No dataset {dataset_id}")
    return dataset


def list_for_project(session: Session, *, project_id: str) -> list[Dataset]:
    return list(
        session.scalars(
            select(Dataset)
            .where(Dataset.project_id == project_id)
            .order_by(Dataset.created_at, Dataset.id)
        )
    )


def versions(session: Session, dataset: Dataset) -> list[DatasetVersion]:
    return list(
        session.scalars(
            select(DatasetVersion)
            .where(DatasetVersion.dataset_id == dataset.id)
            .order_by(DatasetVersion.version)
        )
    )


def get_version(
    session: Session, *, dataset: Dataset, version: int | None = None, version_id: str | None = None
) -> DatasetVersion:
    """Resolve a version by number or by id, inside ``dataset``."""
    if version_id is not None:
        row = session.scalar(
            select(DatasetVersion).where(
                DatasetVersion.id == version_id, DatasetVersion.dataset_id == dataset.id
            )
        )
        if row is None:
            raise not_found(f"No dataset version {version_id} in dataset {dataset.id}")
        return row
    target = version if version is not None else dataset.current_version
    row = session.scalar(
        select(DatasetVersion).where(
            DatasetVersion.dataset_id == dataset.id, DatasetVersion.version == target
        )
    )
    if row is None:
        raise not_found(f"No version {target} of dataset {dataset.id}")
    return row


def items_of(session: Session, version: DatasetVersion) -> list[DatasetItem]:
    return list(
        session.scalars(
            select(DatasetItem)
            .where(DatasetItem.dataset_version_id == version.id)
            .order_by(DatasetItem.line_no)
        )
    )


def items_to_parsed(rows: list[DatasetItem]) -> list[ParsedItem]:
    """Reconstitute a version as parsed items, for export and digest checks."""
    return [
        ParsedItem(
            line_no=row.line_no,
            input=row.input,
            expected_output=row.expected_output,
            expected_tools=list(row.expected_tools or []),
            expected_facts=list(row.expected_facts or []),
            tags=list(row.tags or []),
            external_id=row.external_id,
            expected_context=list(row.expected_context or []),
            expected_tool_calls=row.expected_tool_calls,
            expected_refusal=row.expected_refusal,
            source_trace_id=row.source_trace_id,
        )
        for row in rows
    ]


def export_jsonl(session: Session, version: DatasetVersion) -> str:
    return canonical_jsonl(items_to_parsed(items_of(session, version)))


def export_csv(session: Session, version: DatasetVersion) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(list(FIELDS))
    for item in items_of(session, version):
        writer.writerow(
            [
                _csv_cell(item.input),
                _csv_cell(item.expected_output),
                CSV_LIST_SEPARATOR.join(item.expected_tools or []),
                CSV_LIST_SEPARATOR.join(item.expected_facts or []),
                CSV_LIST_SEPARATOR.join(item.expected_context or []),
                CSV_LIST_SEPARATOR.join(item.tags or []),
                item.external_id or "",
                ""
                if item.expected_tool_calls is None
                else json.dumps(item.expected_tool_calls, sort_keys=True),
                "" if item.expected_refusal is None else str(item.expected_refusal).lower(),
            ]
        )
    return buffer.getvalue()


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


#: The split names a version may define. Free-form names would let two versions of
#: the same dataset disagree about what "holdout" means, and the gate that consumes
#: them would silently compare different populations.
ALLOWED_SPLITS: Final = ("dev", "test", "holdout", "train")


def assign_splits(
    session: Session,
    version: DatasetVersion,
    *,
    seed: int,
    splits: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assign every item to a split, deterministically, from ``seed``.

    The hash is over ``seed:content_hash`` and not over the item's position, so
    re-importing the same rows in a different order produces the same assignment —
    which is what makes a holdout set a holdout set rather than "whatever ended up
    in the second half of the file this time" (PR-M08-06).

    Weights are cumulative over ``[0, 1)``; the last configured split takes the
    remainder, so floats cannot leave an item unassigned.
    """
    if not splits:
        raise invalid_payload([{"path": "splits", "message": "At least one split is required"}])
    names = [str(entry.get("name", "")).strip() for entry in splits]
    if any(name not in ALLOWED_SPLITS for name in names):
        raise invalid_payload(
            [
                {
                    "path": "splits",
                    "message": f"Split names must be one of {list(ALLOWED_SPLITS)}; got {names}",
                }
            ]
        )
    if len(set(names)) != len(names):
        raise invalid_payload([{"path": "splits", "message": "Split names must be unique"}])
    weights: list[float] = []
    for entry in splits:
        try:
            weight = float(entry.get("weight", 0))
        except (TypeError, ValueError):
            raise invalid_payload(
                [{"path": "splits", "message": "Weights must be numbers"}]
            ) from None
        if weight <= 0:
            raise invalid_payload([{"path": "splits", "message": "Weights must be positive"}])
        weights.append(weight)
    total = sum(weights)
    boundaries: list[tuple[str, float]] = []
    running = 0.0
    for name, weight in zip(names, weights, strict=True):
        running += weight / total
        boundaries.append((name, running))

    counts = {name: 0 for name in names}
    for item in session.scalars(
        select(DatasetItem).where(DatasetItem.dataset_version_id == version.id)
    ):
        raw = hashlib.sha256(f"{seed}:{item.content_hash}".encode()).hexdigest()
        point = int(raw[:8], 16) / 0xFFFFFFFF
        chosen = boundaries[-1][0]
        for name, edge in boundaries:
            if point < edge:
                chosen = name
                break
        item.split = chosen
        counts[chosen] += 1

    config = {"seed": seed, "splits": splits, "counts": counts}
    version.split_config = config
    session.flush()
    return config


def split_summary(version: DatasetVersion) -> dict[str, Any]:
    config = version.split_config or {}
    return {
        "seed": config.get("seed"),
        "splits": config.get("splits"),
        "counts": config.get("counts"),
    }


def items_in_split(
    session: Session, version: DatasetVersion, split: str | None
) -> list[DatasetItem]:
    query = select(DatasetItem).where(DatasetItem.dataset_version_id == version.id)
    if split:
        query = query.where(DatasetItem.split == split)
    return list(session.scalars(query.order_by(DatasetItem.line_no)))


def promote(
    session: Session,
    auth: AuthContext,
    dataset: Dataset,
    *,
    entries: list[dict[str, Any]],
) -> DatasetVersion:
    """Copy the current version, append promoted cases, and mint a new version.

    Promotion is a curation act, not a scrape: the caller supplies the input and
    the expectation, and the trace id is checked to exist in this project. An
    automatically harvested "golden set" of unlabelled traffic is a dataset of
    unanswerable questions, so nothing is promoted without an expectation stated by
    a human (PR-M08-07).
    """
    if not entries:
        raise invalid_payload([{"path": "items", "message": "Nothing to promote"}])
    current = latest_version(session, dataset)
    if current is None:  # pragma: no cover - a dataset always has v1
        raise not_found(f"Dataset {dataset.id} has no versions")
    existing = items_to_parsed(items_of(session, current))
    next_line = max((item.line_no for item in existing), default=0) + 1

    added: list[ParsedItem] = []
    issues: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        trace_id = str(entry.get("traceId", "")).strip()
        if not trace_id:
            issues.append({"path": f"items.{index}.traceId", "message": "Required"})
            continue
        trace = session.scalar(
            select(Trace).where(Trace.id == trace_id, Trace.project_id == auth.project_id)
        )
        if trace is None:
            issues.append(
                {
                    "path": f"items.{index}.traceId",
                    "message": f"No trace {trace_id} in this project",
                }
            )
            continue
        item = _item_from_mapping(
            {
                "input": entry.get("input"),
                "expectedOutput": entry.get("expectedOutput"),
                "expectedTools": entry.get("expectedTools"),
                "expectedFacts": entry.get("expectedFacts"),
                "expectedContext": entry.get("expectedContext"),
                "expectedToolCalls": entry.get("expectedToolCalls"),
                "expectedRefusal": entry.get("expectedRefusal"),
                "tags": entry.get("tags"),
            },
            line_no=next_line,
            errors=issues,
        )
        if item is None:
            continue
        added.append(
            ParsedItem(
                line_no=next_line,
                input=item.input,
                expected_output=item.expected_output,
                expected_tools=item.expected_tools,
                expected_facts=item.expected_facts,
                tags=sorted({*item.tags, "promoted"}),
                external_id=None,
                expected_context=item.expected_context,
                expected_tool_calls=item.expected_tool_calls,
                expected_refusal=item.expected_refusal,
                source_trace_id=trace_id,
            )
        )
        next_line += 1
    if issues:
        raise invalid_payload(issues)

    combined = existing + added
    return _store_version(
        session,
        auth,
        dataset,
        items=combined,
        version=current.version + 1,
        fmt="api",
        notes=f"promoted {len(added)} trace(s) from v{current.version}",
        report={"promotedFrom": current.version, "promotedCount": len(added)},
    )


def lineage(session: Session, dataset: Dataset) -> dict[str, Any]:
    """Which runs used which version, and which items came from which trace.

    Deliberately two joins and no caching: this is the query an auditor runs, and
    "it might be stale" is not an acceptable answer to "where did this number come
    from" (PR-M08-09).
    """
    rows: list[dict[str, Any]] = []
    for version in versions(session, dataset):
        runs = list(
            session.execute(
                select(Run.id, Run.status, Run.started_at, Run.level)
                .where(Run.dataset_version_id == version.id)
                .order_by(Run.created_at)
            )
        )
        promoted = list(
            session.scalars(
                select(DatasetItem)
                .where(
                    DatasetItem.dataset_version_id == version.id,
                    DatasetItem.source_trace_id.is_not(None),
                )
                .order_by(DatasetItem.line_no)
            )
        )
        rows.append(
            {
                "version": version.version,
                "digest": version.digest,
                "itemCount": version.item_count,
                "createdAt": version.created_at.astimezone(UTC).isoformat()
                if version.created_at
                else None,
                "report": version.report or {},
                "splits": (version.split_config or {}).get("splits"),
                "runs": [
                    {
                        "id": run.id,
                        "status": run.status,
                        "level": run.level,
                        "startedAt": run.started_at.astimezone(UTC).isoformat()
                        if run.started_at
                        else None,
                    }
                    for run in runs
                ],
                "promotedItems": [
                    {
                        "itemId": item.id,
                        "lineNo": item.line_no,
                        "sourceTraceId": item.source_trace_id,
                    }
                    for item in promoted
                ],
            }
        )
    return {"datasetId": dataset.id, "versions": rows}


def latest_version(session: Session, dataset: Dataset) -> DatasetVersion | None:
    return session.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id)
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )


def assert_not_referenced(session: Session, version: DatasetVersion) -> None:
    """Refuse to delete a version a run still points at (PR-M08-10)."""
    referencing = list(
        session.scalars(select(Run.id).where(Run.dataset_version_id == version.id).limit(5))
    )
    if referencing:
        raise conflict("dataset version is referenced by retained runs: " + ", ".join(referencing))


def to_wire(dataset: Dataset, *, latest: DatasetVersion | None = None) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return value.astimezone(UTC).isoformat() if value else None

    return {
        "id": dataset.id,
        "name": dataset.name,
        "description": dataset.description,
        "currentVersion": dataset.current_version,
        "itemCount": latest.item_count if latest else None,
        "digest": latest.digest if latest else None,
        "createdAt": iso(dataset.created_at),
        "updatedAt": iso(dataset.updated_at),
    }


def version_to_wire(version: DatasetVersion) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return value.astimezone(UTC).isoformat() if value else None

    return {
        "id": version.id,
        "version": version.version,
        "digest": version.digest,
        "itemCount": version.item_count,
        "sourceFormat": version.source_format,
        "notes": version.notes,
        "report": version.report or {},
        "splits": (version.split_config or {}).get("splits"),
        "createdAt": iso(version.created_at),
    }


def item_to_wire(item: DatasetItem) -> dict[str, Any]:
    return {
        "id": item.id,
        "lineNo": item.line_no,
        "input": item.input,
        "expectedOutput": item.expected_output,
        "expectedTools": item.expected_tools,
        "expectedFacts": item.expected_facts,
        "expectedContext": item.expected_context,
        "expectedToolCalls": item.expected_tool_calls,
        "expectedRefusal": item.expected_refusal,
        "tags": item.tags,
        "externalId": item.external_id,
        "split": item.split,
        "sourceTraceId": item.source_trace_id,
    }


def count_items(session: Session, version: DatasetVersion) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(DatasetItem)
            .where(DatasetItem.dataset_version_id == version.id)
        )
        or 0
    )
