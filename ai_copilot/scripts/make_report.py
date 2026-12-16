"""Generate an executive Markdown report from the local analytical database."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collections_ai import analysis, data, insights  # noqa: E402
from collections_ai.tools import parse_month  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-month", default="2026-02")
    parser.add_argument("--to-month", default="2026-03")
    parser.add_argument("--output", type=Path, default=Path("ai_copilot/build/executive_report.md"))
    args = parser.parse_args()
    con = data.connect()
    try:
        text = analysis.insights_markdown(con, parse_month(args.from_month), parse_month(args.to_month))
        text += "\n\n" + insights.markdown(insights.generate(con, parse_month(args.from_month), parse_month(args.to_month)))
    finally:
        con.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
