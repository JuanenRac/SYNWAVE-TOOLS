# =============================================================================
# SYNWAVE - src/synwave_tools/records.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Checks a log of records, one JSON document per line, against a schema of SYNWAVE-CORE.

    python -m synwave_tools.records --core ../SYNWAVE-CORE --schema event log.jsonl

The schemas and their checker are read from the SYNWAVE-CORE checkout given; nothing is copied here. For events it
also reports a sequence number that goes back or skips within one source and boot.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path


def load_checker(core: Path):
    """The `schema` module of a SYNWAVE-CORE checkout."""
    path = core / "src" / "synwave_core" / "schema.py"
    spec = importlib.util.spec_from_file_location("synwave_core_schema", path)
    if spec is None or not path.is_file():
        raise OSError(f"no SYNWAVE-CORE checkout at {core}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(lines, schema_name: str, checker) -> list[tuple[int, str]]:
    """(line number, problem) of every record that is wrong."""
    schema = checker.load_schema(schema_name)
    last: dict[tuple[str, str], int] = {}
    found: list[tuple[int, str]] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            found.append((number, "not a JSON document"))
            continue
        wrong = checker.errors(record, schema)
        found += [(number, problem) for problem in wrong]
        if schema_name != "event" or wrong:
            continue
        stream = (record["source"], record["boot_id"])
        previous = last.get(stream)
        if previous is not None and record["sequence"] <= previous:
            found.append((number, f"sequence {record['sequence']} does not follow {previous}"))
        elif previous is not None and record["sequence"] > previous + 1:
            found.append((number, f"{record['sequence'] - previous - 1} events are missing before sequence {record['sequence']}"))
        last[stream] = record["sequence"]
    return found


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check a log of JSON records against a schema of SYNWAVE-CORE.")
    parser.add_argument("log")
    parser.add_argument("--core", required=True, help="path of a SYNWAVE-CORE checkout")
    parser.add_argument("--schema", required=True, help="schema name, for example event or telemetry")
    options = parser.parse_args(arguments)
    try:
        checker = load_checker(Path(options.core))
        lines = Path(options.log).read_text(encoding="utf-8").splitlines()
        found = check(lines, options.schema, checker)
    except (OSError, ValueError) as error:
        print(f"RECORDS=ERROR {error}")
        return 2
    for number, problem in found:
        print(f"line {number}: {problem}")
    print(f"RECORDS={'FAIL' if found else 'PASS'} problems={len(found)}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
