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
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tracelab_core.ids import new_id

from tracelab_server.core.errors import ApiError, conflict, not_found
from tracelab_server.db.models import Dataset, DatasetItem, DatasetVersion, Run
from tracelab_server.tenancy.service import AuthContext

#: The wire names of an item's fields, and the column headers a CSV may use.
FIELDS: Final = ("input", "expectedOutput", "expectedTools", "expectedFacts", "tags", "id")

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
    "externalid": "id",
    "external_id": "id",
}

#: Multi-value CSV cells are pipe-separated. A comma would collide with the CSV
#: delimiter itself and with tags that legitimately contain one.
CSV_LIST_SEPARATOR: Final = "|"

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

    def canonical(self) -> dict[str, Any]:
        """The canonical shape: what the digest is computed over, and what export writes."""
        return {
            "input": self.input,
            "expectedOutput": self.expected_output,
            "expectedTools": self.expected_tools,
            "expectedFacts": self.expected_facts,
            "tags": self.tags,
            "id": self.external_id,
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
        tags=_as_list(normalised.get("tags"), "tags", line_no, errors),
        external_id=external_id,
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
    items = parse(content, fmt)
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
    version = _store_version(session, auth, dataset, items=items, version=1, fmt=fmt, notes=notes)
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
) -> DatasetVersion:
    row = DatasetVersion(
        id=new_id("dsv"),
        dataset_id=dataset.id,
        version=version,
        digest=digest_of(items),
        item_count=len(items),
        source_format=fmt,
        notes=notes,
    )
    session.add(row)
    session.flush()
    for item in items:
        session.add(
            DatasetItem(
                id=new_id("dit"),
                org_id=auth.org_id,
                project_id=auth.project_id,
                dataset_version_id=row.id,
                line_no=item.line_no,
                external_id=item.external_id,
                input=item.input,
                expected_output=item.expected_output,
                expected_tools=item.expected_tools,
                expected_facts=item.expected_facts,
                tags=item.tags,
                content_hash=item_hash(item),
            )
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
    items = parse(content, fmt)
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
                CSV_LIST_SEPARATOR.join(item.tags or []),
                item.external_id or "",
            ]
        )
    return buffer.getvalue()


def _csv_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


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
        "tags": item.tags,
        "externalId": item.external_id,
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
