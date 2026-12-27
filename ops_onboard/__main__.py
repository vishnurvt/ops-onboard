# The module CLI exposes initialization, deterministic fixture generation, demo loading,
# readiness reporting and the field-matching evaluation.

from __future__ import annotations

import argparse
import sys

from ops_onboard.demo import generate
from ops_onboard.evaluation import evaluate
from ops_onboard.service import Platform


# Print the figures quoted in docs/ENGINEERING.md, plus the misses behind them.
def print_evaluation() -> None:
    for split in ("tuning", "held_out"):
        result = evaluate(split)
        print(f"{split}: {result['feeds']} feeds, {result['fields']} fields")
        for label, field in (("right field ranked first", "first_choice_correct"), ("right field in top three", "in_top_three"), ("fields pre-filled correctly", "prefilled_coverage"), ("pre-filled choices that are right", "prefilled_precision")):
            print(f"  {result[field]:>6.1%}  {label}")
        for miss in result["mistakes"]:
            print(f"          {miss['feed']}: {miss['field']} should be {miss['expected']}, suggested {miss['suggested'] or 'nothing'}")


# Dispatch a small explicit command set. Generating fixtures does not require customer
# operational state; initialization/demo preserve history, and report evaluates the selected
# customer.
def main():
    # Windows consoles often default to a legacy code page that cannot print report text.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m ops_onboard", description="Ops Onboard local operations")
    parser.add_argument("command", choices=["init", "demo", "generate", "report", "eval"])
    parser.add_argument("--customer", default="alpha")
    args = parser.parse_args()
    if args.command == "generate":
        for path in generate():
            print(path)
        return
    if args.command == "eval":
        print_evaluation()
        return
    platform = Platform()
    platform.initialize(demo=args.command == "demo")
    print(platform.report(args.customer) if args.command == "report" else f"Ops Onboard {args.command}: complete. Existing history preserved.")


if __name__ == "__main__":
    main()
