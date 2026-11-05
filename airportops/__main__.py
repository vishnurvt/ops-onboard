# The module CLI exposes initialization, deterministic fixture generation, demo loading and
# readiness reporting through the same application services.

from __future__ import annotations

import argparse

from airportops.demo import generate
from airportops.service import Platform


# Dispatch a small explicit command set. Generating fixtures does not require customer
# operational state; initialization/demo preserve history, and report evaluates the selected
# customer.
def main():
    parser = argparse.ArgumentParser(description="AirportOps Onboard local operations")
    parser.add_argument("command", choices=["init", "demo", "generate", "report"])
    parser.add_argument("--customer", default="alpha")
    args = parser.parse_args()
    if args.command == "generate":
        for path in generate():
            print(path)
        return
    platform = Platform()
    platform.initialize(demo=args.command == "demo")
    print(platform.report(args.customer) if args.command == "report" else f"AirportOps {args.command}: complete. Existing history preserved.")


if __name__ == "__main__":
    main()
