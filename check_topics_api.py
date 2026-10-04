"""Probe the read-only topic API without starting the polling scheduler."""

import argparse
import json

from fastapi.testclient import TestClient

from app.main import app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()
    response = TestClient(app).get("/api/analysis/topics", params={"days": args.days})
    response.raise_for_status()
    print(json.dumps(response.json(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
