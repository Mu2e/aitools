from __future__ import annotations

import argparse
import functools
import html
import importlib.metadata
import logging
import os
import re
import sys
from datetime import datetime, timezone
from fnmatch import fnmatch
from typing import Any

import mcplog
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

LOGGER = logging.getLogger("metacat_mcp")


def _server_version() -> str:
    """Resolved from the installed package's metadata -- itself derived from
    the nearest git tag by setuptools_scm at build/install time (see
    pyproject.toml). Falls back gracefully for a raw checkout run without an
    install (e.g. `python -m metacat_mcp.server` against source directly)."""
    try:
        return importlib.metadata.version("metacat-mcp")
    except importlib.metadata.PackageNotFoundError:
        return "unknown (not installed as a package)"

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 8002

# Most rows one call returns; a larger limit is reduced, with a warning.
MAX_LIMIT = 1000

# Mu2e's production MetaCat instance -- stable for years, same endpoints
# `setupmu2e-art.sh` + `muse setup ops` export as METACAT_SERVER_URL /
# METACAT_AUTH_SERVER_URL. Baked in here as the fallback default (env vars
# still take priority when set) so a systemd deploy works out of the box
# without needing --metacat-server-url/--metacat-auth-server-url at
# install-unit time, same as dqm-mcp's DEFAULT_QE_NOCACHE_URL.
DEFAULT_METACAT_SERVER_URL = "https://metacat.fnal.gov:9443/mu2e_meta_prod/app"
DEFAULT_METACAT_AUTH_SERVER_URL = "https://metacat.fnal.gov:8143/auth/mu2e"

READ_ONLY_INSTRUCTIONS = """
Read-only metacat MCP server for Mu2e data discovery.

JARGON INTERPRETATION GUIDE:
- 'art files' or 'art datasets' → use name_pattern='*.art'
- 'raw data' or 'raw files' → use name_pattern='raw.*'
- 'simulation' or 'sim data' → use name_pattern='sim.*'
- 'digitized' or 'dig data' → use name_pattern='dig.*'
- 'reconstructed' or 'reco data' → use name_pattern='rec.*' or 'mcs.*'
- 'ntuples' → use name_pattern='ntd.*.root' for data, 'nts.*.root' for simulation
- 'log files' → use name_pattern='*.log'
- 'production datasets' → use namespace='mu2e' (collaboration-owned)
- 'my datasets' or 'user datasets' → use namespace='<username>' or '<username>_*'
- 'recent datasets' → use created_after_iso_utc with appropriate date

FILE NAMING CONVENTION:
Mu2e files follow: data_tier.owner.description.configuration.sequencer.file_format
- data_tier: sim, dig, mcs, raw, rec, nts, ntd, etc.
- owner: 'mu2e' for production, username for personal
- file_format: .art, .root, .fcl, .log, etc.

NAMESPACE GUIDANCE:
- Collaboration datasets: namespace='mu2e' (always 'mu2e', never 'mu2')
- User datasets: namespace='<username>' or '<username>_*'

FILE PATHS AND URLS:
Tools that return file names (get_dataset_details, query_dataset_files) can also
return the full path or URL for each file -- pass include_url=true. Translation is
done by mdh (mdh_names.MFile.url), the same naming convention the rest of Mu2e uses.
- schema: 'path' (a bare /pnfs path, the default), 'root' (xrootd), 'http', 'dcap',
  or 'sam'. Use 'root' or 'http' for reading a file over the network; 'path' only
  works where /pnfs is mounted.
- location: 'disk' (/pnfs/mu2e/persistent/datasets), 'tape' (/pnfs/mu2e/tape,
  tape-backed dCache), 'scratch', or 'nersc'. Omit it and the server probes ONE
  file to see where the dataset actually is, preferring disk over tape -- reading
  a disk replica avoids a tape stage. 'nersc' supports only schema path/sam.
Returned URLs are naming-convention paths: for the probed location the file is
known to exist, but an explicitly requested location is not verified.
Translation is per-FILE. A Mu2e file name has 6 dot-separated fields (it carries a
sequencer); the 5-field form is a DATASET name and has no file path of its own.
Datasets are named by the dataset_did argument; files come back in the results.

Use discover_datasets with appropriate filters. Do not perform write operations.
"""


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.environ.get("METACAT_MCP_LOG_LEVEL", "INFO"),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _client():
    try:
        from metacat.webapi import MetaCatClient
    except Exception as exc:
        raise RuntimeError(
            "Could not import metacat.webapi.MetaCatClient. "
            "Install the 'metacat-client' package (pip/uv) into this server's venv."
        ) from exc

    server_url = os.environ.get("METACAT_SERVER_URL", DEFAULT_METACAT_SERVER_URL)
    auth_server_url = os.environ.get("METACAT_AUTH_SERVER_URL", DEFAULT_METACAT_AUTH_SERVER_URL)
    return MetaCatClient(server_url=server_url, auth_server_url=auth_server_url)


def _utc_iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _matches_name(name: str, pattern: str | None) -> bool:
    if not pattern:
        return True
    return fnmatch(name, pattern)


def _parse_utc(value: str | None) -> datetime | None:
    """An ISO 8601 date or time as an aware datetime; no offset means UTC."""
    if not value or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"{value!r} is not an ISO 8601 date or time, such as 2026-12-10 or 2026-12-10T13:49:00Z"
        ) from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_epoch_from_iso(value: str | None) -> float | None:
    dt = _parse_utc(value)
    return None if dt is None else dt.timestamp()


def _mql_time(dt: datetime) -> str:
    """A time as an MQL literal for comparison with created_timestamp.

    It must be a quoted string: metacat passes the literal through to a
    Postgres timestamptz comparison, which rejects a bare number. It must
    carry an offset: without one the database reads it as US Central time.
    """
    return f"'{dt.isoformat()}'"


def _clamp_limit(limit: int, warnings: list[str]) -> int:
    if limit > MAX_LIMIT:
        warnings.append(
            f"limit {limit} reduced to the maximum of {MAX_LIMIT}; use offset to get further results."
        )
    return max(1, min(limit, MAX_LIMIT))


def _error_text(exc: Exception) -> str:
    """The exception's message, without the HTML page and server traceback
    that metacat sends as the body of an application error."""
    text = str(exc)
    if "<html" in text.lower():
        text = re.split(r"<pre>", text, maxsplit=1, flags=re.IGNORECASE)[0]
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())
    return text[:1000]


def _wrap(fn):
    """Turn an exception into a ToolError carrying a readable message.

    The SDK reports any other exception to the caller as a bare "Error
    executing tool <name>". ValueError is the bad-argument case; anything
    else is also logged with a traceback, since the caller gets one line.
    """

    @functools.wraps(fn)
    def inner(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except ValueError as e:
            raise ToolError(f"bad_request: {e}") from e
        except Exception as e:  # noqa: BLE001 -- deliberately broad, see docstring
            LOGGER.exception("metacat-mcp tool %s failed", fn.__name__)
            raise ToolError(f"tool_failed: {type(e).__name__}: {_error_text(e)}") from e

    return inner


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _metadata_int(file_obj: dict[str, Any], key: str) -> int | None:
    metadata = file_obj.get("metadata")
    if not isinstance(metadata, dict):
        return None
    return _as_int(metadata.get(key))


def _dataset_record(ds: dict[str, Any]) -> dict[str, Any]:
    namespace = ds.get("namespace")
    name = ds.get("name")
    did = f"{namespace}:{name}" if namespace and name else None
    return {
        "did": did,
        "namespace": namespace,
        "name": name,
        "file_count": ds.get("file_count"),
        "created_timestamp": ds.get("created_timestamp"),
        "created_iso_utc": _utc_iso(ds.get("created_timestamp")),
        "metadata": ds.get("metadata", {}),
        "frozen": ds.get("frozen"),
        "monotonic": ds.get("monotonic"),
        "description": ds.get("description"),
    }


def _file_record(f: dict[str, Any]) -> dict[str, Any]:
    namespace = f.get("namespace")
    name = f.get("name")
    did = f"{namespace}:{name}" if namespace and name else None
    return {
        "did": did,
        "namespace": namespace,
        "name": name,
        "size": f.get("size"),
        "fid": f.get("fid"),
        "created_timestamp": f.get("created_timestamp"),
        "created_iso_utc": _utc_iso(f.get("created_timestamp")),
        "checksums": f.get("checksums", {}),
        "metadata": f.get("metadata", {}),
    }


# Locations and schemas understood by mdh_names.MParameters. Mirrored here so
# the tools can validate and advertise them without importing mdh at module
# import time (the import is lazy, same as the metacat client's).
MDH_LOCATIONS = ("disk", "tape", "scratch", "nersc")
MDH_SCHEMAS = ("path", "http", "root", "dcap", "sam")

# Disk before tape, per the rule that a disk replica is preferred when one
# exists: reading from /pnfs/mu2e/persistent avoids a tape stage entirely.
# scratch and nersc are never probed -- they are selected explicitly only,
# since scratch is volatile and nersc is not reachable from this host.
LOCATION_PROBE_ORDER = ("disk", "tape")


def _mdh_mfile():
    """mdh_names.MFile, imported lazily so that an mdh-less environment only
    fails on the tools that actually ask for a URL (mirrors _client())."""
    try:
        from mdh_names import MFile
    except Exception as exc:
        raise RuntimeError(
            "Could not import mdh_names.MFile. Install the 'mu2e-mdh' package "
            "(the plain install, NOT the [full] extra) into this server's venv."
        ) from exc
    return MFile


def _url_error(name: str, namespace: str, exc: Exception) -> str:
    """Explain why a name could not be turned into a file URL.

    The common case worth naming explicitly: the 5-field form (no sequencer) is
    a DATASET name, which MFile correctly rejects and MDataset accepts. Only a
    file has a path, so there is nothing to translate -- but "did not have 6
    fields" alone reads like a malformed name rather than a category error.
    """
    try:
        from mdh_names import MDataset

        MDataset(name=name, namespace=namespace)
    except Exception:
        return str(exc)
    return (
        f"{exc} -- this is a valid DATASET name, not a file name. Only files have "
        "paths; a file name carries a sequencer (6 fields). Use query_dataset_files "
        "to list this dataset's files, then translate those."
    )


def _mdh_available() -> bool:
    try:
        _mdh_mfile()
        return True
    except Exception:
        return False


def _file_url(name: str, namespace: str, location: str, schema: str) -> str:
    """Translate a Mu2e file name into a path or URL at `location`.

    Pure naming-convention arithmetic inside mdh -- it reports where the file
    *would* live, and does not itself check that anything is there.
    """
    MFile = _mdh_mfile()
    return MFile(name=name, namespace=namespace).url(location=location, schema=schema)


def _exists(path: str) -> bool:
    # A namespace stat on the NFS-mounted dCache: no tape stage is triggered.
    # OSError (dCache hiccup, permissions) is treated as "not here" rather than
    # failing the whole call -- the caller still gets a URL, just from the
    # fallback location, and the warning records that the probe was unreliable.
    try:
        return os.path.exists(path)
    except OSError:
        return False


def _detect_location(name: str, namespace: str) -> tuple[str | None, list[dict[str, Any]]]:
    """Probe ONE file to decide whether a dataset sits on disk or on tape.

    Returns the first location in LOCATION_PROBE_ORDER that has the file, plus
    the per-location probe results for transparency. (None, ...) when the file
    is at neither -- the caller decides the fallback.
    """
    probed: list[dict[str, Any]] = []
    for loc in LOCATION_PROBE_ORDER:
        try:
            path = _file_url(name, namespace, loc, "path")
        except Exception as exc:
            probed.append({"location": loc, "checked": None, "found": False, "error": str(exc)})
            continue
        found = _exists(path)
        probed.append({"location": loc, "checked": path, "found": found})
        if found:
            return loc, probed
    return None, probed


def _add_urls(
    records: list[dict[str, Any]],
    location: str | None,
    schema: str,
) -> dict[str, Any]:
    """Attach a `url` to every record, resolving the location once if needed.

    Mutates `records` in place and returns a summary describing which location
    was used and how it was chosen. Per-record failures (a name that is not a
    standard 6-field Mu2e file name, say) become `url_error` on that record
    rather than an exception for the whole call.
    """
    if schema not in MDH_SCHEMAS:
        raise ValueError(f"schema must be one of: {sorted(MDH_SCHEMAS)}")
    if location is not None and location not in MDH_LOCATIONS:
        raise ValueError(f"location must be one of: {sorted(MDH_LOCATIONS)}")
    if location == "nersc" and schema not in {"path", "sam"}:
        raise ValueError("location 'nersc' supports only schema 'path' or 'sam'")

    info: dict[str, Any] = {
        "location": location,
        "schema": schema,
        "location_source": "explicit" if location else None,
        "probe": None,
        "warnings": [],
    }

    resolved = location
    if resolved is None:
        # "Check one file": probe the first record whose name mdh can parse,
        # then apply that answer to the whole batch. Datasets are stored as a
        # unit, so one file is representative and N stats are not needed.
        probe_target = None
        for rec in records:
            if rec.get("name") and rec.get("namespace"):
                probe_target = rec
                break

        if probe_target is None:
            resolved = "tape"
            info["location_source"] = "default"
            info["warnings"].append(
                "No usable file name to probe; defaulted to location='tape'."
            )
        else:
            found, probed = _detect_location(probe_target["name"], probe_target["namespace"])
            info["probe"] = {"file": probe_target["name"], "checked": probed}
            if found:
                resolved = found
                info["location_source"] = "probed"
            else:
                resolved = "tape"
                info["location_source"] = "default"
                info["warnings"].append(
                    f"Probe file {probe_target['name']} was found at neither "
                    f"{' nor '.join(LOCATION_PROBE_ORDER)}; defaulted to location='tape'. "
                    "URLs are naming-convention paths and may not resolve."
                )
        info["location"] = resolved

    for rec in records:
        name, namespace = rec.get("name"), rec.get("namespace")
        if not name or not namespace:
            rec["url_error"] = "record has no name/namespace to translate"
            continue
        try:
            rec["url"] = _file_url(name, namespace, resolved, schema)
        except Exception as exc:
            rec["url_error"] = _url_error(name, namespace, exc)

    return info


# mcp>=2.0 renamed FastMCP -> MCPServer; created at module scope (registry-mcp
# / dqm-mcp pattern) rather than inside a factory function, so tools are
# decorated once at import time.
mcp = MCPServer("metacat", instructions=READ_ONLY_INSTRUCTIONS)

# Set once by main() from CLI args before mcp.run(); read per-request by the
# tools/routes below.
_state: dict[str, Any] = {
    "host": DEFAULT_HOST,
    "port": DEFAULT_PORT,
}


@mcp.tool(
    description=(
        "Discover datasets with explicit filters. Read-only. "
        "Use filters instead of raw query syntax. Times are ISO 8601, UTC unless they "
        "carry an offset. limit is at most 1000."
    )
)
@_wrap
def discover_datasets(
    namespace: str = "mu2e",
    name_pattern: str | None = None,
    created_after_iso_utc: str | None = None,
    created_before_iso_utc: str | None = None,
    non_empty: bool | None = None,
    min_file_count: int | None = None,
    max_file_count: int | None = None,
    oldest_first: bool = False,
    limit: int = 100,
    offset: int = 0,
    include_metadata: bool = False,
) -> dict[str, Any]:
    client = _client()

    warnings: list[str] = []
    limit = _clamp_limit(limit, warnings)
    offset = max(0, offset)

    created_after = _to_epoch_from_iso(created_after_iso_utc)
    created_before = _to_epoch_from_iso(created_before_iso_utc)

    scanned = 0
    rows: list[dict[str, Any]] = []

    # Use wildcard pattern for namespace matching
    namespace_pattern = f"{namespace}*" if namespace and not namespace.endswith("*") else namespace

    datasets = client.list_datasets(
        namespace_pattern=namespace_pattern,
        with_counts=False,
    )

    for ds in datasets:
        scanned += 1
        name = ds.get("name")
        if not isinstance(name, str):
            continue
        if not _matches_name(name, name_pattern):
            continue

        created = ds.get("created_timestamp")
        if created_after is not None and (created is None or created < created_after):
            continue
        if created_before is not None and (created is None or created > created_before):
            continue

        row = _dataset_record(ds)

        # Count-based filters require count fetch if not already available.
        need_count = (
            non_empty is not None
            or min_file_count is not None
            or max_file_count is not None
        )
        if need_count and row["did"]:
            details = client.get_dataset(did=row["did"], exact_file_count=False)
            row["file_count"] = details.get("file_count", 0)

        count = row.get("file_count")
        if non_empty is True and (count is None or count <= 0):
            continue
        if non_empty is False and (count is None or count != 0):
            continue
        if min_file_count is not None and (count is None or count < min_file_count):
            continue
        if max_file_count is not None and (count is None or count > max_file_count):
            continue

        if not include_metadata:
            row.pop("metadata", None)

        rows.append(row)

    rows.sort(
        key=lambda item: (item.get("created_timestamp") is None, item.get("created_timestamp")),
        reverse=not oldest_first,
    )

    total = len(rows)
    paged = rows[offset : offset + limit]

    if (min_file_count is not None or max_file_count is not None or non_empty is not None) and scanned > 1000:
        warnings.append(
            "Count-based filtering on broad scope may be slow; narrow namespace/name/time first."
        )

    return {
        "applied_filters": {
            "namespace": namespace,
            "name_pattern": name_pattern,
            "created_after_iso_utc": created_after_iso_utc,
            "created_before_iso_utc": created_before_iso_utc,
            "non_empty": non_empty,
            "min_file_count": min_file_count,
            "max_file_count": max_file_count,
            "oldest_first": oldest_first,
            "limit": limit,
            "offset": offset,
            "include_metadata": include_metadata,
        },
        "total_matches": total,
        "returned": len(paged),
        "results": paged,
        "warnings": warnings,
    }


@mcp.tool(
    description=(
        "Get dataset details by DID, optionally with an example file and metadata keys. "
        "Set include_url=true to also translate the sample file name into a path or URL "
        "(schema: path/http/root/dcap/sam; location: disk/tape/scratch/nersc, auto-detected "
        "disk-then-tape when omitted). Read-only."
    )
)
@_wrap
def get_dataset_details(
    dataset_did: str,
    include_sample_file: bool = True,
    include_sample_metadata: bool = True,
    include_url: bool = False,
    location: str | None = None,
    schema: str = "path",
) -> dict[str, Any]:
    client = _client()

    dataset = client.get_dataset(did=dataset_did, exact_file_count=False)
    out: dict[str, Any] = {
        "dataset": _dataset_record(dataset),
        "sample_file": None,
        "sample_metadata_keys": [],
    }

    if include_sample_file:
        files = list(client.query(f"files from {dataset_did} limit 1", with_metadata=False))
        if files:
            sample = _file_record(files[0])
            if include_sample_metadata and sample.get("did"):
                obj = client.get_file(
                    did=sample["did"], with_metadata=True, with_provenance=False
                )
                if obj is not None:
                    sample["metadata"] = obj.get("metadata", {})
                    out["sample_metadata_keys"] = sorted(sample["metadata"].keys())
            out["sample_file"] = sample

    if include_url:
        samples = [out["sample_file"]] if out.get("sample_file") else []
        out["url_info"] = _add_urls(samples, location, schema)

    return out


@mcp.tool(
    description=(
        "Query files from one dataset using common filters (time, size, events, run/subrun) "
        "and sorting. Set include_url=true to also translate each file name into a path or "
        "URL (schema: path/http/root/dcap/sam; location: disk/tape/scratch/nersc). When "
        "location is omitted, one file is probed to see whether the dataset is on disk or "
        "tape-backed dCache, disk preferred. Times are ISO 8601, UTC unless they carry an "
        "offset. limit is at most 1000; use offset for more. Read-only."
    )
)
@_wrap
def query_dataset_files(
    dataset_did: str,
    created_after_iso_utc: str | None = None,
    created_before_iso_utc: str | None = None,
    size_min: int | None = None,
    size_max: int | None = None,
    events_min: int | None = None,
    events_max: int | None = None,
    run_min: int | None = None,
    run_max: int | None = None,
    subrun_min: int | None = None,
    subrun_max: int | None = None,
    sort_by: str = "created_timestamp",
    sort_order: str = "desc",
    limit: int = 100,
    offset: int = 0,
    include_metadata: bool = False,
    include_url: bool = False,
    location: str | None = None,
    schema: str = "path",
) -> dict[str, Any]:
    allowed_sort = {"created_timestamp", "size", "run", "subrun", "n_events", "name"}
    if sort_by not in allowed_sort:
        raise ValueError(f"sort_by must be one of: {sorted(allowed_sort)}")
    if sort_order not in {"asc", "desc"}:
        raise ValueError("sort_order must be 'asc' or 'desc'")

    clauses: list[str] = []
    warnings: list[str] = []

    limit = _clamp_limit(limit, warnings)
    offset = max(0, offset)

    created_after = _parse_utc(created_after_iso_utc)
    if created_after is not None:
        clauses.append(f"created_timestamp >= {_mql_time(created_after)}")

    created_before = _parse_utc(created_before_iso_utc)
    if created_before is not None:
        clauses.append(f"created_timestamp <= {_mql_time(created_before)}")

    if size_min is not None:
        clauses.append(f"size >= {size_min}")
    if size_max is not None:
        clauses.append(f"size <= {size_max}")

    where = f" where {' and '.join(clauses)}" if clauses else ""
    query = f"files from {dataset_did}{where}"

    client = _client()
    need_metadata = (
        include_metadata
        or events_min is not None
        or events_max is not None
        or run_min is not None
        or run_max is not None
        or subrun_min is not None
        or subrun_max is not None
        or sort_by in {"run", "subrun", "n_events"}
    )

    rows = list(
        client.query(
            query,
            with_metadata=need_metadata,
            with_provenance=False,
        )
    )

    if (subrun_min is not None or subrun_max is not None) and run_min is None and run_max is None:
        warnings.append(
            "subrun_min/subrun_max are interpreted across rs.first_subrun/rs.last_subrun only; "
            "because subrun numbers restart each run, pair subrun filters with run_min/run_max "
            "for precise semantics."
        )

    filtered_rows: list[dict[str, Any]] = []
    for row in rows:
        nevent = _metadata_int(row, "rse.nevent")
        first_run = _metadata_int(row, "rs.first_run")
        last_run = _metadata_int(row, "rs.last_run")
        first_subrun = _metadata_int(row, "rs.first_subrun")
        last_subrun = _metadata_int(row, "rs.last_subrun")

        if events_min is not None and (nevent is None or nevent < events_min):
            continue
        if events_max is not None and (nevent is None or nevent > events_max):
            continue

        if run_min is not None and (last_run is None or last_run < run_min):
            continue
        if run_max is not None and (first_run is None or first_run > run_max):
            continue

        if subrun_min is not None and (last_subrun is None or last_subrun < subrun_min):
            continue
        if subrun_max is not None and (first_subrun is None or first_subrun > subrun_max):
            continue

        filtered_rows.append(row)

    reverse = sort_order == "desc"

    def _sort_key(item: dict[str, Any]) -> tuple[bool, Any]:
        if sort_by == "created_timestamp":
            value = _as_int(item.get("created_timestamp"))
        elif sort_by == "size":
            value = _as_int(item.get("size"))
        elif sort_by == "name":
            value = item.get("name")
        elif sort_by == "n_events":
            value = _metadata_int(item, "rse.nevent")
        elif sort_by == "run":
            value = _metadata_int(item, "rs.first_run")
        else:  # subrun
            value = _metadata_int(item, "rs.first_subrun")
        return (value is None, value)

    filtered_rows.sort(key=_sort_key, reverse=reverse)
    paged_rows = filtered_rows[offset : offset + limit]

    results = [_file_record(r) for r in paged_rows]
    if not include_metadata:
        for r in results:
            r.pop("metadata", None)

    url_info = None
    if include_url:
        url_info = _add_urls(results, location, schema)
        warnings.extend(url_info.pop("warnings"))

    return {
        "dataset_did": dataset_did,
        "query": query,
        "url_info": url_info,
        "applied_filters": {
            "created_after_iso_utc": created_after_iso_utc,
            "created_before_iso_utc": created_before_iso_utc,
            "size_min": size_min,
            "size_max": size_max,
            "events_min": events_min,
            "events_max": events_max,
            "events_field": "metadata.rse.nevent",
            "run_min": run_min,
            "run_max": run_max,
            "run_fields": ["metadata.rs.first_run", "metadata.rs.last_run"],
            "subrun_min": subrun_min,
            "subrun_max": subrun_max,
            "subrun_fields": ["metadata.rs.first_subrun", "metadata.rs.last_subrun"],
            "sort_by": sort_by,
            "sort_order": sort_order,
            "limit": limit,
            "offset": offset,
            "include_metadata": include_metadata,
            "include_url": include_url,
            "location": location,
            "schema": schema,
        },
        "total_matches": len(filtered_rows),
        "returned": len(results),
        "results": results,
        "warnings": warnings,
    }


@mcp.tool(description="Return server capabilities and safe-usage guidance.")
@_wrap
def get_server_info() -> dict[str, Any]:
    return {
        "name": "metacat",
        "version": _server_version(),
        "read_only": True,
        "transport": "streamable-http",
        "auth_mode": "no explicit token by default (environment-driven)",
        "write_tools_exposed": False,
        "metacat": {
            "server_url": os.environ.get("METACAT_SERVER_URL", DEFAULT_METACAT_SERVER_URL),
            "auth_server_url": os.environ.get("METACAT_AUTH_SERVER_URL", DEFAULT_METACAT_AUTH_SERVER_URL),
        },
        "url_translation": {
            "available": _mdh_available(),
            "provider": "mdh_names.MFile.url (package: mu2e-mdh, plain install)",
            "locations": list(MDH_LOCATIONS),
            "schemas": list(MDH_SCHEMAS),
            "probe_order": list(LOCATION_PROBE_ORDER),
            "enabled_by": "include_url=true on get_dataset_details / query_dataset_files",
        },
        "notes": [
            "Uses metacat.webapi.MetaCatClient() (pip package: metacat-client), defaulting to "
            "Mu2e's production MetaCat server; override via the METACAT_SERVER_URL / "
            "METACAT_AUTH_SERVER_URL environment variables.",
            "Count-based dataset filtering can be slow at broad scope.",
            "Use discover_datasets filters before expensive detail calls.",
            "Collaboration namespace naming uses 'mu2e' (never 'mu2').",
            "User-owned namespaces are typically <username> or <username>_*.",
            "include_url=true returns paths/URLs via mdh; with no explicit location the "
            "server stats one file (disk first, then tape) and applies that location to "
            "the whole result set.",
        ],
        "tools": [
            "discover_datasets",
            "get_dataset_details",
            "query_dataset_files",
            "get_server_info",
        ],
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="metacat-mcp", description=__doc__)
    parser.add_argument(
        "--host",
        default=os.environ.get("METACAT_MCP_HOST", DEFAULT_HOST),
        help="bind address (default: %(default)s)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("METACAT_MCP_PORT", str(DEFAULT_PORT))),
        help="bind port (default: %(default)s)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="import/construct only, then exit -- does not bind a socket",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    _configure_logging()
    args = _parse_args(argv)

    _state["host"] = args.host
    _state["port"] = args.port

    if args.check:
        _client()
        server_url = os.environ.get("METACAT_SERVER_URL", DEFAULT_METACAT_SERVER_URL)
        print(
            f"OK: metacat_mcp constructed and metacat.webapi.MetaCatClient imported "
            f"(host={args.host} port={args.port} metacat_server_url={server_url})"
        )
        return

    LOGGER.info("Starting metacat MCP server over streamable-http on %s:%s", args.host, args.port)
    mcplog.attach(mcp, "metacat")
    mcp.run(transport="streamable-http", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
