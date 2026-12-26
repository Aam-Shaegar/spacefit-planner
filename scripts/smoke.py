import os
from time import monotonic, sleep
from uuid import uuid4

import httpx


def smoke(origin: str) -> None:
    with httpx.Client(base_url=origin, trust_env=False, timeout=10) as client:
        client.get("/health/ready").raise_for_status()
        info = client.post("/api/v1/session").raise_for_status().json()
        query = {
            "catalogRevision": info["catalogRevision"],
            "furnitureRevision": "home-7",
            "route": {"from": "entrance", "to": "balcony", "widthMm": 800},
            "preferences": [{"goal": "desks_near_window", "weight": 3}],
        }

        def check(body: dict) -> dict:
            key = uuid4().hex

            def submit():
                return (
                    client.post("/api/v1/searches", headers={"Idempotency-Key": key}, json=body)
                    .raise_for_status()
                    .json()
                )

            job = submit()
            assert submit() == job
            deadline = monotonic() + 15
            while monotonic() < deadline:
                status = client.get("/api/v1/searches/" + job["id"]).raise_for_status().json()
                assert status["state"] not in {"failed", "cancelled"}, status["state"]
                match = next(
                    (card for card in status["results"] if card["planRevision"] == "p17-4"), None
                )
                if match:
                    return (
                        client.get("/api/v1/layouts/" + match["layoutId"]).raise_for_status().json()
                    )
                sleep(0.05)
            raise TimeoutError("Не получена синтетическая планировка p17-4")

        first = check(query)
        assert first["status"] == "verified" and first["clearanceMm"] == {
            "nominal": 950,
            "lowerBound": 900,
        }
        assert first["trajectory"]
        furniture = first["furniture"]
        furniture["parentId"] = furniture["id"]
        furniture["id"] = uuid4().hex
        for item in furniture["items"]:
            pos = next(p for p in first["positions"] if p["itemId"] == item["id"])
            item["fixed"] = {k: v for k, v in pos.items() if k != "itemId"}
            if item["id"] == "sofa":
                item["depthMm"] = 1100
        client.post("/api/v1/furniture", json=furniture).raise_for_status()
        second = check({**query, "furnitureRevision": furniture["id"]})
        assert second["status"] == "needs_measurement" and second["clearanceMm"] == {
            "nominal": 800,
            "lowerBound": 750,
        }
        print(first["status"], first["clearanceMm"], "→", second["status"], second["clearanceMm"])
        client.delete("/api/v1/session").raise_for_status()


if __name__ == "__main__":
    smoke(os.environ["SPACEFIT_ORIGIN"])
