"""Build a validated local pedestrian GraphML from an OSM PBF extract.

Requires the Osmium command-line tool. The input PBF is never modified.
Only OSM ways carrying a highway tag, plus their referenced nodes, are
converted to XML before the existing provenance-aware GraphML builder runs.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from backend.build_offline_graph import DEFAULT_OUTPUT, build_graph, parse_required_point, sha256_file


def _run_osmium(executable: str, arguments: list[str]) -> subprocess.CompletedProcess[str]:
    """Run Osmium and surface a useful error without swallowing stderr."""
    result = subprocess.run(
        [executable, *arguments],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "no diagnostic output").strip()
        raise RuntimeError(
            f"Osmium command failed (exit {result.returncode}): "
            f"{' '.join([executable, *arguments])}\n{detail[-4000:]}"
        )
    return result


def read_pbf_replication_timestamp(executable: str, input_pbf: Path) -> str | None:
    """Read the actual extract replication timestamp from the PBF header.

    Do not substitute the latest individual object's edit time: it is not
    necessarily the extract's snapshot timestamp.
    """
    result = subprocess.run(
        [
            executable,
            "fileinfo",
            "--get=header.option.osmosis_replication_timestamp",
            str(input_pbf),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"OSM PBF has an invalid replication timestamp in its header: {value!r}"
        ) from exc
    if parsed.tzinfo is None:
        raise ValueError("OSM PBF replication timestamp must include a timezone.")
    return parsed.isoformat()


def _resolve_collection_date(
    supplied_date: str | None,
    replication_timestamp: str | None,
) -> tuple[str, str]:
    """Resolve collection date from a verified header or explicit user input."""
    header_date = None
    if replication_timestamp:
        header_date = datetime.fromisoformat(replication_timestamp).date()

    if supplied_date is not None:
        try:
            explicit_date = date.fromisoformat(supplied_date)
        except ValueError as exc:
            raise ValueError("--collection-date must use YYYY-MM-DD.") from exc
        if header_date is not None and explicit_date != header_date:
            raise ValueError(
                "--collection-date conflicts with the PBF replication timestamp "
                f"({header_date.isoformat()})."
            )
        return explicit_date.isoformat(), "explicit_user_supplied"

    if header_date is None:
        raise ValueError(
            "The PBF header has no replication timestamp. Supply "
            "--collection-date using the extract's actual snapshot date. "
            "Do not infer it from the filename or the latest object edit time."
        )
    return header_date.isoformat(), "pbf_replication_header"


def _update_provenance_sidecar(
    graph_path: Path,
    *,
    input_pbf: Path,
    source_pbf_sha256: str,
    source_url: str | None,
    replication_timestamp: str | None,
    collection_date: str,
    collection_date_source: str,
    osmium_version: str,
) -> Path:
    """Make the original PBF—not a temporary conversion—the recorded source."""
    sidecar = graph_path.with_suffix(graph_path.suffix + ".provenance.json")
    if not sidecar.is_file():
        raise FileNotFoundError(f"Graph builder did not create provenance sidecar: {sidecar}")
    with sidecar.open("r", encoding="utf-8") as source:
        payload: dict[str, Any] = json.load(source)

    payload.update({
        "source_file_name": input_pbf.name,
        "source_file_sha256": source_pbf_sha256,
        "source_file_size_bytes": input_pbf.stat().st_size,
        "input_format": "OSM PBF",
        "source_url": source_url,
        "source_url_status": "recorded" if source_url else "not_recorded",
        "source_description": (
            "Original PBF download URL supplied by the user."
            if source_url else
            "Original PBF URL was not recorded; the local source file and SHA-256 are recorded."
        ),
        "source_pbf_replication_timestamp": replication_timestamp,
        "collection_date": collection_date,
        "collection_date_source": collection_date_source,
        "conversion": {
            "tool": "Osmium",
            "version": osmium_version,
            "pipeline": [
                "osmium tags-filter w/highway (referenced nodes retained)",
                "osmium cat -f osm",
                "OSMnx graph_from_xml",
            ],
            "filter_semantics": (
                "All ways with a highway tag plus their referenced nodes; "
                "conservative pedestrian-access filtering is applied by SafeWalk."
            ),
        },
    })

    temporary = sidecar.with_name(sidecar.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as target:
            json.dump(payload, target, indent=2, sort_keys=True)
            target.write("\n")
        os.replace(temporary, sidecar)
    finally:
        temporary.unlink(missing_ok=True)
    return sidecar


def build_graph_from_pbf(
    input_pbf: Path,
    output_graphml: Path,
    *,
    source_url: str | None,
    collection_date: str | None,
    required_points: list[tuple[float, float]],
) -> dict[str, Any]:
    """Filter a local PBF, convert it to XML and run the shared graph validator."""
    input_pbf = input_pbf.expanduser().resolve()
    output_graphml = output_graphml.expanduser().resolve()
    if not input_pbf.is_file():
        raise FileNotFoundError(f"OSM PBF extract not found: {input_pbf}")
    if input_pbf.suffix.lower() != ".pbf":
        raise ValueError("Input must be an OSM PBF file (.pbf or .osm.pbf).")
    if input_pbf == output_graphml:
        raise ValueError("Input PBF and output GraphML paths must be different.")
    if not required_points:
        raise ValueError("At least one --require-point LAT,LON is required.")
    if source_url is not None and not source_url.strip().startswith(("https://", "http://")):
        raise ValueError("--source-url, when supplied, must be the original HTTP(S) download URL.")

    osmium = shutil.which("osmium")
    if not osmium:
        raise RuntimeError(
            "The Osmium CLI was not found on PATH. Install osmium-tool and retry."
        )

    source_pbf_sha256 = sha256_file(input_pbf)
    replication_timestamp = read_pbf_replication_timestamp(osmium, input_pbf)
    resolved_date, collection_date_source = _resolve_collection_date(
        collection_date,
        replication_timestamp,
    )

    version_result = _run_osmium(osmium, ["--version"])
    osmium_version = (version_result.stdout or version_result.stderr).strip().splitlines()[0]

    with tempfile.TemporaryDirectory(prefix="safewalk-pbf-build-") as temp_name:
        temp_dir = Path(temp_name)
        filtered_pbf = temp_dir / "highway_ways.osm.pbf"
        filtered_xml = temp_dir / "highway_ways.osm"

        # Osmium automatically keeps all nodes referenced by the selected ways.
        # Do not pass -R / --omit-referenced here.
        _run_osmium(osmium, [
            "tags-filter",
            "-o",
            str(filtered_pbf),
            str(input_pbf),
            "w/highway",
        ])
        _run_osmium(osmium, [
            "cat",
            "-f",
            "osm",
            "-o",
            str(filtered_xml),
            str(filtered_pbf),
        ])

        result = build_graph(
            filtered_xml,
            output_graphml,
            source_url=source_url,
            collection_date=resolved_date,
            required_points=required_points,
        )

    sidecar = _update_provenance_sidecar(
        output_graphml,
        input_pbf=input_pbf,
        source_pbf_sha256=source_pbf_sha256,
        source_url=source_url,
        replication_timestamp=replication_timestamp,
        collection_date=resolved_date,
        collection_date_source=collection_date_source,
        osmium_version=osmium_version,
    )
    result.update({
        "source_pbf": str(input_pbf),
        "source_pbf_sha256": source_pbf_sha256,
        "source_pbf_replication_timestamp": replication_timestamp,
        "collection_date": resolved_date,
        "collection_date_source": collection_date_source,
        "provenance_path": str(sidecar),
        "conversion_tool": osmium_version,
    })
    return result


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Local OSM PBF extract.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Candidate GraphML output.")
    parser.add_argument("--source-url", default=None, help="Original PBF download URL, only when known.")
    parser.add_argument(
        "--collection-date",
        default=None,
        help="Actual PBF snapshot date (YYYY-MM-DD); inferred only from a PBF replication header timestamp.",
    )
    parser.add_argument(
        "--require-point",
        action="append",
        type=parse_required_point,
        required=True,
        metavar="LAT,LON",
        help="Required demo coverage checkpoint; repeat for all endpoints/areas.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    result = build_graph_from_pbf(
        args.input,
        args.output,
        source_url=args.source_url,
        collection_date=args.collection_date,
        required_points=args.require_point,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
