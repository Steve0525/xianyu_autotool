from __future__ import annotations

import argparse
import hashlib
import io
import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

from PIL import Image


BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from app.database import sync_collected_item_to_imported_product  # noqa: E402
from app.services.xianyu_collection import normalize_image_url  # noqa: E402


DB_PATH = BASE_DIR / "data" / "products.db"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def image_info(path: Path) -> tuple[int, int, int]:
    try:
        with Image.open(path) as opened:
            return opened.width, opened.height, path.stat().st_size
    except Exception:
        return 0, 0, 0


def is_thumbnail(path: Path) -> bool:
    width, height, size = image_info(path)
    return not width or (max(width, height) < 500 and size < 100_000)


def download_original(url: str, target_dir: Path, position: int) -> tuple[str, tuple[int, int, int]]:
    original_url = normalize_image_url(url)
    request = urllib.request.Request(original_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
    with Image.open(io.BytesIO(body)) as opened:
        width, height = opened.size
        image_format = opened.format
    if max(width, height) < 500 or len(body) < 20_000:
        raise ValueError(f"原图请求仍返回低清文件：{width}x{height}, {len(body)} bytes")
    suffix = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "GIF": ".gif"}.get(
        image_format, ".jpg"
    )
    digest = hashlib.sha256(body).hexdigest()[:16]
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{position:02d}_{digest}{suffix}"
    if not target.exists():
        target.write_bytes(body)
    relative = "/" + target.relative_to(BASE_DIR).as_posix()
    return relative, (width, height, len(body))


def main() -> None:
    parser = argparse.ArgumentParser(description="Replace saved Xianyu thumbnails with original images")
    parser.add_argument("--product", action="append", type=int, default=[])
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()

    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    where = "p.id IN (%s)" % ",".join("?" for _ in args.product) if args.product else "1=1"
    rows = connection.execute(
        f"""
        SELECT p.id, p.source_item_id, p.image_paths, p.source_snapshot_id,
               c.image_paths AS collected_image_paths, c.spec_groups, c.sku_items, c.raw_snapshot
        FROM products p
        JOIN collected_items c ON c.id = p.source_snapshot_id
        WHERE {where} AND p.image_paths LIKE '%/uploads/recovered/%'
        ORDER BY p.id
        """,
        tuple(args.product),
    ).fetchall()

    repaired_products = []
    skipped_products = []
    failed_products = []
    for row in rows:
        current_paths = json.loads(row["image_paths"] or "[]")
        current_files = [BASE_DIR / str(path).lstrip("/") for path in current_paths]
        if not args.all and not any(is_thumbnail(path) for path in current_files):
            skipped_products.append(row["id"])
            continue
        snapshot = json.loads(row["raw_snapshot"] or "{}")
        editor = snapshot.get("editor") or {}
        source_urls = editor.get("image_urls") or (snapshot.get("public") or {}).get("image_urls") or []
        if not source_urls:
            failed_products.append({"product_id": row["id"], "error": "采集快照没有原始图片 URL"})
            continue
        try:
            target_dir = BASE_DIR / "uploads" / "recovered" / "repaired" / str(row["source_item_id"])
            new_paths = []
            url_paths: dict[str, str] = {}
            dimensions = []
            for index, url in enumerate(source_urls, start=1):
                relative, info = download_original(str(url), target_dir, index)
                new_paths.append(relative)
                url_paths[str(url)] = relative
                url_paths[normalize_image_url(str(url))] = relative
                dimensions.append(info)

            spec_groups = json.loads(row["spec_groups"] or "[]")
            raw_groups = editor.get("spec_groups") or []
            raw_value_urls = {
                (str(group.get("name") or ""), str(value.get("name") or "")): str(value.get("image_url") or "")
                for group in raw_groups
                for value in group.get("values") or []
                if isinstance(value, dict)
            }
            for group in spec_groups:
                group_name = str(group.get("name") or group.get("spec_name") or "")
                for value in group.get("values") or []:
                    if not isinstance(value, dict):
                        continue
                    source_url = raw_value_urls.get((group_name, str(value.get("name") or "")), "")
                    if source_url:
                        if source_url not in url_paths and normalize_image_url(source_url) not in url_paths:
                            relative, _ = download_original(source_url, target_dir, len(new_paths) + 1)
                            url_paths[source_url] = relative
                            url_paths[normalize_image_url(source_url)] = relative
                        value["image_path"] = url_paths.get(source_url) or url_paths[normalize_image_url(source_url)]

            sku_items = json.loads(row["sku_items"] or "[]")
            if spec_groups:
                first_group = spec_groups[0]
                first_name = str(first_group.get("name") or first_group.get("spec_name") or "")
                value_images = {
                    str(value.get("name") or ""): str(value.get("image_path") or "")
                    for value in first_group.get("values") or []
                    if isinstance(value, dict)
                }
                for sku in sku_items:
                    values = sku.get("spec_values") or {}
                    if isinstance(values, dict):
                        sku["image_path"] = value_images.get(str(values.get(first_name) or ""), "")

            connection.execute(
                """
                UPDATE collected_items
                SET image_paths = ?, spec_groups = ?, sku_items = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    json.dumps(new_paths, ensure_ascii=False),
                    json.dumps(spec_groups, ensure_ascii=False),
                    json.dumps(sku_items, ensure_ascii=False),
                    row["source_snapshot_id"],
                ),
            )
            connection.commit()
            if not sync_collected_item_to_imported_product(int(row["source_snapshot_id"])):
                raise RuntimeError("正式商品同步失败")
            repaired_products.append(
                {"product_id": row["id"], "images": len(new_paths), "dimensions": dimensions}
            )
            print(f"repaired product {row['id']}: {len(new_paths)} images", flush=True)
        except Exception as exc:
            failed_products.append({"product_id": row["id"], "error": str(exc)})
            print(f"failed product {row['id']}: {exc}", flush=True)

    connection.close()
    print(
        json.dumps(
            {
                "repaired": repaired_products,
                "skipped": skipped_products,
                "failed": failed_products,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
