"""Export, import and compare the validated graph with a local Neo4j instance."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collections_ai import config, data, graph, neo4j_io  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--merge", action="store_true", help="Explicit additive import; default is atomic owned snapshot replacement")
    parser.add_argument("--load", action="store_true", help="Import to local server and verify counts")
    parser.add_argument("--output", type=Path, default=Path("ai_copilot/build/graph.jsonl"))
    parser.add_argument("--input", type=Path, help="Restore a previously exported local JSONL graph")
    args = parser.parse_args()
    config.load_env_file()
    if args.input:
        g = neo4j_io.read_export(args.input)
    else:
        con = data.connect()
        try:
            g = graph.build_graph(con)
        finally:
            con.close()
    neo4j_io.export_graph(g, args.output)
    print(f"Exported {g.number_of_nodes()} nodes and {g.number_of_edges()} edges to {args.output}")
    if args.load:
        driver = neo4j_io.configured_driver()
        try:
            neo4j_io.load_graph(driver, g, replace=not args.merge)
            report = neo4j_io.consistency(driver, g)
            print(json.dumps(report, indent=2))
            if not report["matches"]:
                raise SystemExit("Neo4j and NetworkX counts differ")
        finally:
            driver.close()


if __name__ == "__main__":
    main()
