"""Run one question from the command line: python -m agents.planner "..." """

import json
import sys

from agents.planner.graph import plan_sync

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or "give me a complete research view on TCS"
    print(json.dumps(plan_sync(q), indent=2, default=str))
