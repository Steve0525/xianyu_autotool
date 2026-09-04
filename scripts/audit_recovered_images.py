from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from PIL import Image


BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "products.db"
QUEUE_PATH = BASE_DIR / "data" / "xianyu_task_queue.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit recovered listing image dimensions")
    parser.add_argument("--include-product", action="append", type=int, default=[])
    parser.add_argument("--batch", type=int, help="Audit every product imported from this batch")
    parser.add_argument("--all", action="store_true", help="Audit every product with recovered images")
    parser.add_argument("--show-source-urls", action="store_true")
    parser.add_argument("--summary-only", action="store_true")
    args = parser.parse_args()

    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8")) if QUEUE_PATH.exists() else []
    product_ids = {int(item["product_id"]) for item in queue}
    product_ids.update(args.include_product)
    if args.batch is not None:
        connection = sqlite3.connect(DB_PATH)
        product_ids.update(
            row[0]
            for row in connection.execute(
                "SELECT id FROM products WHERE import_batch_id = ?", (args.batch,)
            )
        )
        connection.close()
    if args.all:
        connection = sqlite3.connect(DB_PATH)
        product_ids.update(
            row[0]
            for row in connection.execute(
                "SELECT id FROM products WHERE image_paths LIKE '%/uploads/recovered/%'"
            )
        )
        connection.close()
    if not product_ids:
        print(json.dumps({"products": [], "summary": {}}, ensure_ascii=False, indent=2))
        return

    placeholders = ",".join("?" for _ in product_ids)
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        f"""
        SELECT p.id, p.name, p.source_item_id, p.image_paths, p.source_snapshot_id,
               c.raw_snapshot
        FROM products p
        LEFT JOIN collected_items c ON c.id = p.source_snapshot_id
        WHERE p.id IN ({placeholders}) ORDER BY p.id
        """,
        tuple(sorted(product_ids)),
    ).fetchall()
    connection.close()

    products = []
    low_resolution_count = 0
    low_resolution_product_ids: set[int] = set()
    total_images = 0
    for row in rows:
        images = []
        for relative in json.loads(row["image_paths"] or "[]"):
            path = BASE_DIR / str(relative).lstrip("/")
            image = {"path": str(relative), "file": path.name}
            try:
                with Image.open(path) as opened:
                    image.update(
                        width=opened.width,
                        height=opened.height,
                        bytes=path.stat().st_size,
                        low_resolution=max(opened.width, opened.height) < 500 and path.stat().st_size < 100_000,
                    )
            except Exception as exc:
                image.update(error=str(exc), low_resolution=True)
            total_images += 1
            low_resolution_count += int(bool(image["low_resolution"]))
            if image["low_resolution"]:
                low_resolution_product_ids.add(int(row["id"]))
            images.append(image)
        product = {
                "product_id": row["id"],
                "source_item_id": row["source_item_id"],
                "name": row["name"],
                "images": images,
            }
        if args.show_source_urls:
            snapshot = json.loads(row["raw_snapshot"] or "{}")
            product["editor_image_urls"] = (snapshot.get("editor") or {}).get("image_urls") or []
            product["public_image_urls"] = (snapshot.get("public") or {}).get("image_urls") or []
        products.append(product)

    print(
        json.dumps(
            {
                "products": [] if args.summary_only else products,
                "summary": {
                    "products": len(products),
                    "images": total_images,
                    "low_resolution_images": low_resolution_count,
                    "low_resolution_product_ids": sorted(low_resolution_product_ids),
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
