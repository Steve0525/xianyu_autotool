from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import contextmanager
from itertools import product as cartesian_product
from pathlib import Path
from typing import Any

from .ai_copy import DEFAULT_TEMPLATES
from .xianyu_content import is_xianyu_platform_boilerplate


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "products.db"


@contextmanager
def get_connection():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                xianyu_title TEXT NOT NULL DEFAULT '',
                manual_title TEXT NOT NULL DEFAULT '',
                manual_description TEXT NOT NULL DEFAULT '',
                ai_title TEXT NOT NULL DEFAULT '',
                ai_description TEXT NOT NULL DEFAULT '',
                copy_status TEXT NOT NULL DEFAULT 'manual',
                ip_name TEXT NOT NULL DEFAULT '',
                character_name TEXT NOT NULL DEFAULT '',
                event_name TEXT NOT NULL DEFAULT '',
                name_variants TEXT NOT NULL DEFAULT '',
                product_type TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                remark TEXT NOT NULL DEFAULT '',
                cost_price REAL NOT NULL DEFAULT 0,
                price REAL NOT NULL DEFAULT 0,
                stock INTEGER NOT NULL DEFAULT 1,
                description TEXT NOT NULL DEFAULT '',
                after_sale TEXT NOT NULL DEFAULT '',
                shipping_note TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                source_account_id INTEGER DEFAULT NULL,
                source_item_id TEXT NOT NULL DEFAULT '',
                import_batch_id INTEGER DEFAULT NULL,
                source_snapshot_id INTEGER DEFAULT NULL,
                publish_settings TEXT NOT NULL DEFAULT '{}',
                import_status TEXT NOT NULL DEFAULT '',
                image_paths TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        ensure_columns(conn)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS copy_templates (
                key TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS product_skus (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                sku_name TEXT NOT NULL,
                price REAL NOT NULL DEFAULT 0,
                stock INTEGER NOT NULL DEFAULT 0,
                image_path TEXT NOT NULL DEFAULT '',
                is_default INTEGER NOT NULL DEFAULT 0,
                remark TEXT NOT NULL DEFAULT '',
                spec_key TEXT NOT NULL DEFAULT '',
                spec_values TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS product_spec_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                spec_name TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS product_spec_values (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER NOT NULL,
                value_name TEXT NOT NULL,
                price REAL DEFAULT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                image_path TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(group_id) REFERENCES product_spec_groups(id) ON DELETE CASCADE
            )
            """
        )
        ensure_sku_columns(conn)
        ensure_spec_value_columns(conn)
        ensure_default_templates(conn)
        ensure_transfer_tables(conn)
        ensure_activity_tables(conn)


def ensure_columns(conn: sqlite3.Connection) -> None:
    existing = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(products)").fetchall()
    }
    columns = {
        "xianyu_title": "TEXT NOT NULL DEFAULT ''",
        "manual_title": "TEXT NOT NULL DEFAULT ''",
        "manual_description": "TEXT NOT NULL DEFAULT ''",
        "ai_title": "TEXT NOT NULL DEFAULT ''",
        "ai_description": "TEXT NOT NULL DEFAULT ''",
        "copy_status": "TEXT NOT NULL DEFAULT 'manual'",
        "ip_name": "TEXT NOT NULL DEFAULT ''",
        "character_name": "TEXT NOT NULL DEFAULT ''",
        "event_name": "TEXT NOT NULL DEFAULT ''",
        "name_variants": "TEXT NOT NULL DEFAULT ''",
        "product_type": "TEXT NOT NULL DEFAULT ''",
        "category": "TEXT NOT NULL DEFAULT ''",
        "remark": "TEXT NOT NULL DEFAULT ''",
        "cost_price": "REAL NOT NULL DEFAULT 0",
        "after_sale": "TEXT NOT NULL DEFAULT ''",
        "shipping_note": "TEXT NOT NULL DEFAULT ''",
        "source_url": "TEXT NOT NULL DEFAULT ''",
        "source_account_id": "INTEGER DEFAULT NULL",
        "source_item_id": "TEXT NOT NULL DEFAULT ''",
        "import_batch_id": "INTEGER DEFAULT NULL",
        "source_snapshot_id": "INTEGER DEFAULT NULL",
        "publish_settings": "TEXT NOT NULL DEFAULT '{}'",
        "import_status": "TEXT NOT NULL DEFAULT ''",
    }
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE products ADD COLUMN {name} {definition}")


def ensure_sku_columns(conn: sqlite3.Connection) -> None:
    existing = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(product_skus)").fetchall()
    }
    columns = {
        "spec_key": "TEXT NOT NULL DEFAULT ''",
        "spec_values": "TEXT NOT NULL DEFAULT '[]'",
    }
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE product_skus ADD COLUMN {name} {definition}")


def ensure_spec_value_columns(conn: sqlite3.Connection) -> None:
    existing = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(product_spec_values)").fetchall()
    }
    columns = {
        "price": "REAL DEFAULT NULL",
    }
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE product_spec_values ADD COLUMN {name} {definition}")


def ensure_transfer_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS xianyu_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            xianyu_user_id TEXT NOT NULL DEFAULT '',
            purpose TEXT NOT NULL DEFAULT 'both',
            profile_key TEXT NOT NULL UNIQUE,
            login_status TEXT NOT NULL DEFAULT 'unknown',
            last_verified_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS collection_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_account_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            detail_limit INTEGER NOT NULL DEFAULT 0,
            current_page INTEGER NOT NULL DEFAULT 0,
            total_pages INTEGER NOT NULL DEFAULT 0,
            total_scanned INTEGER NOT NULL DEFAULT 0,
            eligible_count INTEGER NOT NULL DEFAULT 0,
            excluded_no_stock_count INTEGER NOT NULL DEFAULT 0,
            excluded_special_count INTEGER NOT NULL DEFAULT 0,
            risk_count INTEGER NOT NULL DEFAULT 0,
            incomplete_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            error_message TEXT NOT NULL DEFAULT '',
            started_at TEXT DEFAULT NULL,
            completed_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(source_account_id) REFERENCES xianyu_accounts(id)
        );

        CREATE TABLE IF NOT EXISTS collected_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            source_account_id INTEGER NOT NULL,
            source_item_id TEXT NOT NULL,
            source_url TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            price_min REAL NOT NULL DEFAULT 0,
            price_max REAL NOT NULL DEFAULT 0,
            stock INTEGER DEFAULT NULL,
            created_time TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'eligible',
            exclusion_reason TEXT NOT NULL DEFAULT '',
            risk_flags TEXT NOT NULL DEFAULT '[]',
            missing_fields TEXT NOT NULL DEFAULT '[]',
            image_paths TEXT NOT NULL DEFAULT '[]',
            spec_groups TEXT NOT NULL DEFAULT '[]',
            sku_items TEXT NOT NULL DEFAULT '[]',
            publish_settings TEXT NOT NULL DEFAULT '{}',
            raw_snapshot TEXT NOT NULL DEFAULT '{}',
            is_trial INTEGER NOT NULL DEFAULT 0,
            imported_product_id INTEGER DEFAULT NULL,
            detail_error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(batch_id) REFERENCES collection_batches(id),
            FOREIGN KEY(source_account_id) REFERENCES xianyu_accounts(id),
            UNIQUE(source_account_id, source_item_id)
        );

        CREATE TABLE IF NOT EXISTS publish_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            target_account_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            verification TEXT NOT NULL DEFAULT '{}',
            error_message TEXT NOT NULL DEFAULT '',
            target_item_id TEXT NOT NULL DEFAULT '',
            started_at TEXT DEFAULT NULL,
            completed_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(product_id) REFERENCES products(id),
            FOREIGN KEY(target_account_id) REFERENCES xianyu_accounts(id)
        );

        CREATE INDEX IF NOT EXISTS idx_collected_items_batch_status
            ON collected_items(batch_id, status);
        CREATE INDEX IF NOT EXISTS idx_publish_jobs_product
            ON publish_jobs(product_id, created_at);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_products_source_item
            ON products(source_account_id, source_item_id)
            WHERE source_account_id IS NOT NULL AND source_item_id != '';
        """
    )
    batch_columns = {row["name"] for row in conn.execute("PRAGMA table_info(collection_batches)").fetchall()}
    if "detail_limit" not in batch_columns:
        conn.execute("ALTER TABLE collection_batches ADD COLUMN detail_limit INTEGER NOT NULL DEFAULT 0")


def ensure_activity_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS activity_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            event_name TEXT NOT NULL DEFAULT '',
            ip_name TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            markup_rate REAL NOT NULL DEFAULT 0,
            fixed_fee REAL NOT NULL DEFAULT 10,
            shipping_fee REAL NOT NULL DEFAULT 0,
            round_to REAL NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'draft',
            share_token TEXT NOT NULL UNIQUE,
            analysis_error TEXT NOT NULL DEFAULT '',
            group_mode TEXT NOT NULL DEFAULT 'merged',
            generate_full_catalog INTEGER NOT NULL DEFAULT 1,
            generate_actual_stock INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS activity_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            image_path TEXT NOT NULL,
            image_kind TEXT NOT NULL DEFAULT 'product',
            original_filename TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(batch_id) REFERENCES activity_batches(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS activity_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            series_name TEXT NOT NULL,
            item_name TEXT NOT NULL,
            character_name TEXT NOT NULL DEFAULT '',
            product_type TEXT NOT NULL DEFAULT '',
            spec_name TEXT NOT NULL DEFAULT '款式',
            original_price REAL NOT NULL DEFAULT 0,
            suggested_price REAL NOT NULL DEFAULT 0,
            stock INTEGER NOT NULL DEFAULT 1,
            component_count INTEGER NOT NULL DEFAULT 1,
            group_name TEXT NOT NULL DEFAULT '全部商品',
            source_image_ids TEXT NOT NULL DEFAULT '[]',
            sku_image_ids TEXT NOT NULL DEFAULT '[]',
            evidence TEXT NOT NULL DEFAULT '',
            confidence REAL NOT NULL DEFAULT 0,
            needs_review INTEGER NOT NULL DEFAULT 1,
            approved INTEGER NOT NULL DEFAULT 0,
            imported_product_id INTEGER DEFAULT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(batch_id) REFERENCES activity_batches(id) ON DELETE CASCADE,
            FOREIGN KEY(imported_product_id) REFERENCES products(id)
        );

        CREATE TABLE IF NOT EXISTS activity_generated_products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            group_mode TEXT NOT NULL DEFAULT 'by_series',
            draft_signature TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(batch_id) REFERENCES activity_batches(id) ON DELETE CASCADE,
            FOREIGN KEY(product_id) REFERENCES products(id) ON DELETE CASCADE,
            UNIQUE(batch_id, product_id)
        );

        CREATE INDEX IF NOT EXISTS idx_activity_images_batch
            ON activity_images(batch_id, id);
        CREATE INDEX IF NOT EXISTS idx_activity_items_batch
            ON activity_items(batch_id, series_name, id);
        CREATE INDEX IF NOT EXISTS idx_activity_generated_products_batch
            ON activity_generated_products(batch_id, id);
        """
    )
    item_columns = {row["name"] for row in conn.execute("PRAGMA table_info(activity_items)").fetchall()}
    if "component_count" not in item_columns:
        conn.execute("ALTER TABLE activity_items ADD COLUMN component_count INTEGER NOT NULL DEFAULT 1")
    if "group_name" not in item_columns:
        conn.execute("ALTER TABLE activity_items ADD COLUMN group_name TEXT NOT NULL DEFAULT '全部商品'")
    if "sku_image_ids" not in item_columns:
        conn.execute("ALTER TABLE activity_items ADD COLUMN sku_image_ids TEXT NOT NULL DEFAULT '[]'")
    batch_columns = {row["name"] for row in conn.execute("PRAGMA table_info(activity_batches)").fetchall()}
    if "group_mode" not in batch_columns:
        conn.execute("ALTER TABLE activity_batches ADD COLUMN group_mode TEXT NOT NULL DEFAULT 'merged'")
    if "generate_full_catalog" not in batch_columns:
        conn.execute("ALTER TABLE activity_batches ADD COLUMN generate_full_catalog INTEGER NOT NULL DEFAULT 1")
    if "generate_actual_stock" not in batch_columns:
        conn.execute("ALTER TABLE activity_batches ADD COLUMN generate_actual_stock INTEGER NOT NULL DEFAULT 0")
    generated_columns = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(activity_generated_products)").fetchall()
    }
    if "draft_signature" not in generated_columns:
        conn.execute(
            "ALTER TABLE activity_generated_products ADD COLUMN draft_signature TEXT NOT NULL DEFAULT ''"
        )


def row_to_product(row: sqlite3.Row) -> dict[str, Any]:
    product = dict(row)
    try:
        product["image_paths"] = json.loads(product.get("image_paths") or "[]")
    except json.JSONDecodeError:
        product["image_paths"] = []
    try:
        product["publish_settings"] = json.loads(product.get("publish_settings") or "{}")
    except json.JSONDecodeError:
        product["publish_settings"] = {}
    return product


def list_products() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    return [row_to_product(row) for row in rows]


def get_product(product_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    return row_to_product(row) if row else None


def create_activity_batch(
    name: str,
    event_name: str = "",
    ip_name: str = "",
    notes: str = "",
    markup_rate: float = 0,
    fixed_fee: float = 10,
    shipping_fee: float = 0,
    round_to: float = 1,
    group_mode: str = "merged",
    generate_full_catalog: bool = True,
    generate_actual_stock: bool = False,
) -> int:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("活动批次名称不能为空")
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO activity_batches (
                name, event_name, ip_name, notes, markup_rate, fixed_fee,
                shipping_fee, round_to, share_token
                , group_mode, generate_full_catalog, generate_actual_stock
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                clean_name,
                event_name.strip(),
                ip_name.strip(),
                notes.strip(),
                max(float(markup_rate), 0),
                max(float(fixed_fee), 0),
                max(float(shipping_fee), 0),
                max(float(round_to), 0.01),
                secrets.token_urlsafe(12),
                "by_category" if group_mode == "by_category" else "merged",
                1 if generate_full_catalog else 0,
                1 if generate_actual_stock else 0,
            ),
        )
        return int(cur.lastrowid)


def list_activity_batches() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT b.*,
                   (SELECT COUNT(*) FROM activity_items i WHERE i.batch_id = b.id) AS item_count,
                   (SELECT COUNT(*) FROM activity_images m WHERE m.batch_id = b.id) AS image_count,
                   (SELECT COUNT(*) FROM activity_items i WHERE i.batch_id = b.id AND i.approved = 1) AS approved_count
            FROM activity_batches b
            ORDER BY b.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_activity_batch(batch_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM activity_batches WHERE id = ?", (batch_id,)).fetchone()
    return dict(row) if row else None


def get_activity_batch_by_token(share_token: str) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM activity_batches WHERE share_token = ?",
            (share_token,),
        ).fetchone()
    return dict(row) if row else None


def update_activity_batch(
    batch_id: int,
    *,
    name: str,
    event_name: str,
    ip_name: str,
    notes: str,
    markup_rate: float,
    fixed_fee: float,
    shipping_fee: float,
    round_to: float,
    status: str | None = None,
    analysis_error: str | None = None,
    group_mode: str | None = None,
    generate_full_catalog: bool | None = None,
    generate_actual_stock: bool | None = None,
) -> None:
    assignments = [
        "name = ?",
        "event_name = ?",
        "ip_name = ?",
        "notes = ?",
        "markup_rate = ?",
        "fixed_fee = ?",
        "shipping_fee = ?",
        "round_to = ?",
        "updated_at = CURRENT_TIMESTAMP",
    ]
    values: list[Any] = [
        name.strip(),
        event_name.strip(),
        ip_name.strip(),
        notes.strip(),
        max(float(markup_rate), 0),
        max(float(fixed_fee), 0),
        max(float(shipping_fee), 0),
        max(float(round_to), 0.01),
    ]
    if status is not None:
        assignments.append("status = ?")
        values.append(status)
    if analysis_error is not None:
        assignments.append("analysis_error = ?")
        values.append(analysis_error)
    if group_mode is not None:
        assignments.append("group_mode = ?")
        values.append("by_category" if group_mode == "by_category" else "merged")
    if generate_full_catalog is not None:
        assignments.append("generate_full_catalog = ?")
        values.append(1 if generate_full_catalog else 0)
    if generate_actual_stock is not None:
        assignments.append("generate_actual_stock = ?")
        values.append(1 if generate_actual_stock else 0)
    values.append(batch_id)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE activity_batches SET {', '.join(assignments)} WHERE id = ?",
            values,
        )


def add_activity_image(
    batch_id: int,
    image_path: str,
    image_kind: str,
    original_filename: str = "",
) -> int:
    kind = image_kind if image_kind in {"product", "gallery", "reference", "sku"} else "gallery"
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO activity_images (batch_id, image_path, image_kind, original_filename)
            VALUES (?, ?, ?, ?)
            """,
            (batch_id, image_path, kind, original_filename),
        )
        return int(cur.lastrowid)


def list_activity_images(batch_id: int) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM activity_images WHERE batch_id = ? ORDER BY id",
            (batch_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def list_activity_items(batch_id: int, approved_only: bool = False) -> list[dict[str, Any]]:
    where = "batch_id = ?"
    if approved_only:
        where += " AND approved = 1"
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM activity_items WHERE {where} ORDER BY series_name, id",
            (batch_id,),
        ).fetchall()
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["source_image_ids"] = json.loads(item.get("source_image_ids") or "[]")
        except json.JSONDecodeError:
            item["source_image_ids"] = []
        try:
            item["sku_image_ids"] = json.loads(item.get("sku_image_ids") or "[]")
        except json.JSONDecodeError:
            item["sku_image_ids"] = []
        items.append(item)
    return items


def replace_activity_items(batch_id: int, items: list[dict[str, Any]]) -> None:
    with get_connection() as conn:
        imported_count = conn.execute(
            "SELECT COUNT(*) FROM activity_items WHERE batch_id = ? AND imported_product_id IS NOT NULL",
            (batch_id,),
        ).fetchone()[0]
        if imported_count:
            raise ValueError("已有草稿生成了正式商品，不能覆盖识别结果")
        conn.execute("DELETE FROM activity_items WHERE batch_id = ?", (batch_id,))
        for item in items:
            conn.execute(
                """
                INSERT INTO activity_items (
                    batch_id, series_name, item_name, character_name, product_type,
                    spec_name, original_price, suggested_price, stock, component_count,
                    group_name, source_image_ids, sku_image_ids, evidence, confidence, needs_review, approved
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    item["series_name"],
                    item["item_name"],
                    item.get("character_name", ""),
                    item.get("product_type", ""),
                    item.get("spec_name", "款式"),
                    max(float(item.get("original_price") or 0), 0),
                    max(float(item.get("suggested_price") or 0), 0),
                    max(int(item.get("stock") or 0), 0),
                    max(int(item.get("component_count") or 1), 1),
                    str(item.get("group_name") or "全部商品").strip() or "全部商品",
                    json.dumps(item.get("source_image_ids") or [], ensure_ascii=False),
                    json.dumps(item.get("sku_image_ids") or [], ensure_ascii=False),
                    item.get("evidence", ""),
                    min(max(float(item.get("confidence") or 0), 0), 1),
                    1 if item.get("needs_review", True) else 0,
                    1 if item.get("approved", False) else 0,
                ),
            )


def create_activity_item(
    batch_id: int,
    series_name: str,
    item_name: str,
    suggested_price: float = 0,
) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO activity_items (
                batch_id, series_name, item_name, suggested_price, confidence,
                needs_review, approved
            )
            VALUES (?, ?, ?, ?, 1, 0, 0)
            """,
            (batch_id, series_name.strip(), item_name.strip(), max(float(suggested_price), 0)),
        )
        return int(cur.lastrowid)


def update_activity_item(
    item_id: int,
    batch_id: int,
    *,
    series_name: str,
    item_name: str,
    character_name: str,
    product_type: str,
    spec_name: str,
    original_price: float,
    suggested_price: float,
    stock: int,
    component_count: int,
    group_name: str,
    sku_image_ids: list[int] | None,
    evidence: str,
    approved: bool,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE activity_items
            SET series_name = ?, item_name = ?, character_name = ?, product_type = ?,
                spec_name = ?, original_price = ?, suggested_price = ?, stock = ?,
                component_count = ?, group_name = ?, sku_image_ids = ?, evidence = ?, needs_review = 0, approved = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND batch_id = ?
            """,
            (
                series_name.strip(),
                item_name.strip(),
                character_name.strip(),
                product_type.strip(),
                spec_name.strip() or "款式",
                max(float(original_price), 0),
                max(float(suggested_price), 0),
                max(int(stock), 0),
                max(int(component_count), 1),
                group_name.strip() or "全部商品",
                json.dumps(sku_image_ids or [], ensure_ascii=False),
                evidence.strip(),
                1 if approved else 0,
                item_id,
                batch_id,
            ),
        )


def bulk_set_activity_items_approved(
    batch_id: int,
    approved: bool,
    only_ready: bool = True,
) -> int:
    where = "batch_id = ? AND imported_product_id IS NULL"
    params: list[Any] = [batch_id]
    if approved and only_ready:
        where += " AND needs_review = 0 AND suggested_price > 0"
    with get_connection() as conn:
        cur = conn.execute(
            f"""
            UPDATE activity_items
            SET approved = ?, updated_at = CURRENT_TIMESTAMP
            WHERE {where}
            """,
            (1 if approved else 0, *params),
        )
        return int(cur.rowcount or 0)


def update_activity_suggested_prices(batch_id: int, prices: dict[int, float]) -> None:
    with get_connection() as conn:
        for item_id, price in prices.items():
            conn.execute(
                """
                UPDATE activity_items
                SET suggested_price = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND batch_id = ? AND imported_product_id IS NULL
                """,
                (max(float(price), 0), int(item_id), batch_id),
            )


def update_activity_item_names(batch_id: int, names: dict[int, str]) -> None:
    with get_connection() as conn:
        for item_id, item_name in names.items():
            conn.execute(
                """
                UPDATE activity_items
                SET item_name = ?, spec_name = '商品类型', updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND batch_id = ? AND imported_product_id IS NULL
                """,
                (str(item_name).strip(), int(item_id), batch_id),
            )


def mark_activity_items_needs_review(batch_id: int, item_ids: list[int]) -> None:
    if not item_ids:
        return
    placeholders = ",".join("?" for _ in item_ids)
    with get_connection() as conn:
        conn.execute(
            f"""
            UPDATE activity_items
            SET needs_review = 1, approved = 0, updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = ? AND id IN ({placeholders})
            """,
            (batch_id, *item_ids),
        )


def mark_activity_items_imported(
    batch_id: int,
    item_ids: list[int],
    product_id: int,
    group_mode: str = "by_series",
    draft_signature: str = "",
) -> None:
    if not item_ids:
        return
    placeholders = ",".join("?" for _ in item_ids)
    with get_connection() as conn:
        # Preserve products generated before repeat-generation was supported.
        conn.execute(
            f"""
            INSERT OR IGNORE INTO activity_generated_products (batch_id, product_id, group_mode)
            SELECT ?, imported_product_id, 'legacy'
            FROM activity_items
            WHERE batch_id = ? AND id IN ({placeholders})
              AND imported_product_id IS NOT NULL
            """,
            (batch_id, batch_id, *item_ids),
        )
        conn.execute(
            f"""
            UPDATE activity_items
            SET imported_product_id = ?, updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = ? AND id IN ({placeholders})
            """,
            (product_id, batch_id, *item_ids),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO activity_generated_products (
                batch_id, product_id, group_mode, draft_signature
            )
            VALUES (?, ?, ?, ?)
            """,
            (batch_id, product_id, group_mode, draft_signature),
        )
        if draft_signature:
            conn.execute(
                """
                UPDATE activity_generated_products
                SET draft_signature = ?
                WHERE batch_id = ? AND product_id = ?
                """,
                (draft_signature, batch_id, product_id),
            )


def list_activity_generated_product_ids(batch_id: int) -> list[int]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT product_id
            FROM activity_generated_products
            WHERE batch_id = ?
            ORDER BY id DESC
            """,
            (batch_id,),
        ).fetchall()
    return [int(row["product_id"]) for row in rows]


def list_activity_generated_products(batch_id: int) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, batch_id, product_id, group_mode, draft_signature, created_at
            FROM activity_generated_products
            WHERE batch_id = ?
            ORDER BY id DESC
            """,
            (batch_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def find_activity_generated_product_by_signature(
    batch_id: int,
    draft_signature: str,
) -> int | None:
    if not draft_signature:
        return None
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT product_id
            FROM activity_generated_products
            WHERE batch_id = ? AND draft_signature = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (batch_id, draft_signature),
        ).fetchone()
    return int(row["product_id"]) if row else None


def create_product(
    name: str,
    price: float,
    stock: int,
    description: str,
    image_paths: list[str],
    xianyu_title: str = "",
    ip_name: str = "",
    character_name: str = "",
    event_name: str = "",
    name_variants: str = "",
    product_type: str = "",
    category: str = "",
    remark: str = "",
    cost_price: float = 0,
    after_sale: str = "",
    shipping_note: str = "",
    manual_title: str = "",
    manual_description: str = "",
    ai_title: str = "",
    ai_description: str = "",
    copy_status: str = "manual",
    source_url: str = "",
    source_account_id: int | None = None,
    source_item_id: str = "",
    import_batch_id: int | None = None,
    source_snapshot_id: int | None = None,
    publish_settings: dict[str, Any] | None = None,
    import_status: str = "",
) -> int:
    manual_title = manual_title or xianyu_title or name
    manual_description = manual_description or description
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO products (
                name, xianyu_title, manual_title, manual_description, ai_title,
                ai_description, copy_status, ip_name, character_name, event_name,
                name_variants, product_type, category, remark, cost_price, price,
                stock, description, after_sale, shipping_note,
                source_url, source_account_id, source_item_id, import_batch_id,
                source_snapshot_id, publish_settings, import_status,
                image_paths
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                xianyu_title,
                manual_title,
                manual_description,
                ai_title,
                ai_description,
                copy_status,
                ip_name,
                character_name,
                event_name,
                name_variants,
                product_type,
                category,
                remark,
                cost_price,
                price,
                stock,
                description,
                after_sale,
                shipping_note,
                source_url,
                source_account_id,
                source_item_id,
                import_batch_id,
                source_snapshot_id,
                json.dumps(publish_settings or {}, ensure_ascii=False),
                import_status,
                json.dumps(image_paths, ensure_ascii=False),
            ),
        )
        return int(cur.lastrowid)


def update_product(
    product_id: int,
    name: str,
    price: float,
    stock: int,
    description: str,
    image_paths: list[str],
    xianyu_title: str = "",
    ip_name: str = "",
    character_name: str = "",
    event_name: str = "",
    name_variants: str = "",
    product_type: str = "",
    category: str = "",
    remark: str = "",
    cost_price: float = 0,
    after_sale: str = "",
    shipping_note: str = "",
    manual_title: str = "",
    manual_description: str = "",
    ai_title: str = "",
    ai_description: str = "",
    copy_status: str = "manual",
    source_url: str = "",
) -> None:
    manual_title = manual_title or xianyu_title or name
    manual_description = manual_description or description
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE products
            SET name = ?, xianyu_title = ?, manual_title = ?,
                manual_description = ?, ai_title = ?, ai_description = ?,
                copy_status = ?, ip_name = ?, character_name = ?,
                event_name = ?, name_variants = ?, product_type = ?, category = ?,
                remark = ?, cost_price = ?, price = ?, stock = ?, description = ?,
                after_sale = ?, shipping_note = ?, source_url = ?, image_paths = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                name,
                xianyu_title,
                manual_title,
                manual_description,
                ai_title,
                ai_description,
                copy_status,
                ip_name,
                character_name,
                event_name,
                name_variants,
                product_type,
                category,
                remark,
                cost_price,
                price,
                stock,
                description,
                after_sale,
                shipping_note,
                source_url,
                json.dumps(image_paths, ensure_ascii=False),
                product_id,
            ),
        )


def delete_product(product_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM product_skus WHERE product_id = ?", (product_id,))
        conn.execute("DELETE FROM products WHERE id = ?", (product_id,))


def duplicate_product(product_id: int) -> int | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not row:
            return None

        product = dict(row)
        duplicated_name = f"{product['name']}（复制）"
        duplicated_title = product.get("manual_title") or product.get("xianyu_title") or product["name"]
        if duplicated_title:
            duplicated_title = f"{duplicated_title}（复制）"

        cur = conn.execute(
            """
            INSERT INTO products (
                name, xianyu_title, manual_title, manual_description, ai_title,
                ai_description, copy_status, ip_name, character_name, event_name,
                name_variants, product_type, category, remark, cost_price, price,
                stock, description, after_sale, shipping_note, source_url,
                publish_settings, image_paths
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                duplicated_name,
                product["xianyu_title"],
                duplicated_title,
                product["manual_description"],
                product["ai_title"],
                product["ai_description"],
                product["copy_status"],
                product["ip_name"],
                product["character_name"],
                product["event_name"],
                product["name_variants"],
                product["product_type"],
                product["category"],
                product["remark"],
                product["cost_price"],
                product["price"],
                product["stock"],
                product["description"],
                product["after_sale"],
                product["shipping_note"],
                product.get("source_url", ""),
                product.get("publish_settings", "{}"),
                product["image_paths"],
            ),
        )
        new_product_id = int(cur.lastrowid)

        duplicate_spec_groups(conn, product_id, new_product_id)

        sku_rows = conn.execute(
            """
            SELECT sku_name, price, stock, image_path, is_default, remark, spec_key, spec_values
            FROM product_skus
            WHERE product_id = ?
            ORDER BY id ASC
            """,
            (product_id,),
        ).fetchall()
        for sku in sku_rows:
            conn.execute(
                """
                INSERT INTO product_skus (
                    product_id, sku_name, price, stock, image_path, is_default, remark,
                    spec_key, spec_values
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_product_id,
                    sku["sku_name"],
                    sku["price"],
                    sku["stock"],
                    sku["image_path"],
                    sku["is_default"],
                    sku["remark"],
                    sku["spec_key"],
                    sku["spec_values"],
                ),
            )

        return new_product_id


def list_skus(product_id: int) -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM product_skus WHERE product_id = ? ORDER BY is_default DESC, id ASC",
            (product_id,),
        ).fetchall()
    skus = []
    for row in rows:
        sku = dict(row)
        try:
            sku["spec_values"] = json.loads(sku.get("spec_values") or "[]")
        except json.JSONDecodeError:
            sku["spec_values"] = []
        skus.append(sku)
    return skus


def list_spec_groups(product_id: int) -> list[dict[str, Any]]:
    with get_connection() as conn:
        group_rows = conn.execute(
            """
            SELECT * FROM product_spec_groups
            WHERE product_id = ?
            ORDER BY position ASC, id ASC
            """,
            (product_id,),
        ).fetchall()
        groups: list[dict[str, Any]] = []
        for group_row in group_rows:
            group = dict(group_row)
            value_rows = conn.execute(
                """
                SELECT * FROM product_spec_values
                WHERE group_id = ?
                ORDER BY position ASC, id ASC
                """,
                (group["id"],),
            ).fetchall()
            group["values"] = [dict(row) for row in value_rows]
            groups.append(group)
    return groups


def spec_groups_to_text(groups: list[dict[str, Any]]) -> str:
    lines = []
    for group in groups:
        values = [
            format_spec_value_text(value)
            for value in group.get("values", [])
            if value.get("value_name")
        ]
        if values:
            lines.append(f"{group['spec_name']}: {', '.join(values)}")
    return "\n".join(lines)


def format_spec_value_text(value: dict[str, Any]) -> str:
    value_name = str(value.get("value_name") or "").strip()
    price = value.get("price")
    if price is None or price == "":
        return value_name
    return f"{value_name}={float(price):g}"


def save_spec_groups_from_text(product_id: int, raw_text: str) -> None:
    groups = parse_spec_groups_text(raw_text)
    with get_connection() as conn:
        product_row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
        if not product_row:
            return

        existing_skus = conn.execute(
            "SELECT sku_name, price, stock, image_path, is_default, remark, spec_key FROM product_skus WHERE product_id = ?",
            (product_id,),
        ).fetchall()
        existing_by_key = {row["spec_key"]: dict(row) for row in existing_skus if row["spec_key"]}
        existing_by_name = {row["sku_name"]: dict(row) for row in existing_skus}

        old_group_ids = [
            row["id"]
            for row in conn.execute("SELECT id FROM product_spec_groups WHERE product_id = ?", (product_id,)).fetchall()
        ]
        for group_id in old_group_ids:
            conn.execute("DELETE FROM product_spec_values WHERE group_id = ?", (group_id,))
        conn.execute("DELETE FROM product_spec_groups WHERE product_id = ?", (product_id,))

        for group_index, group in enumerate(groups):
            cur = conn.execute(
                """
                INSERT INTO product_spec_groups (product_id, spec_name, position)
                VALUES (?, ?, ?)
                """,
                (product_id, group["name"], group_index),
            )
            group_id = int(cur.lastrowid)
            for value_index, value in enumerate(group["values"]):
                conn.execute(
                    """
                    INSERT INTO product_spec_values (group_id, value_name, price, position)
                    VALUES (?, ?, ?, ?)
                    """,
                    (group_id, value["name"], value.get("price"), value_index),
                )

        if not groups:
            return

        generated = build_sku_combinations(groups)
        generated_keys = {item["spec_key"] for item in generated}
        conn.execute(
            "DELETE FROM product_skus WHERE product_id = ? AND (spec_key != '' OR sku_name NOT IN (%s))"
            % ",".join("?" for _ in generated),
            (product_id, *[item["sku_name"] for item in generated]),
        )

        product_data = dict(product_row)
        for index, item in enumerate(generated):
            previous = existing_by_key.get(item["spec_key"]) or existing_by_name.get(item["sku_name"]) or {}
            row = conn.execute(
                "SELECT id FROM product_skus WHERE product_id = ? AND spec_key = ?",
                (product_id, item["spec_key"]),
            ).fetchone()
            values_json = json.dumps(item["spec_values"], ensure_ascii=False)
            if row:
                conn.execute(
                    """
                    UPDATE product_skus
                    SET sku_name = ?, spec_values = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (item["sku_name"], values_json, row["id"]),
                )
                continue
            conn.execute(
                """
                INSERT INTO product_skus (
                    product_id, sku_name, price, stock, image_path, is_default, remark,
                    spec_key, spec_values
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    product_id,
                    item["sku_name"],
                    item.get("price") if item.get("price") is not None else previous.get("price", product_data.get("price", 0)),
                    previous.get("stock", product_data.get("stock", 0)),
                    previous.get("image_path", ""),
                    1 if index == 0 else 0,
                    previous.get("remark", ""),
                    item["spec_key"],
                    values_json,
                ),
            )


def parse_spec_groups_text(raw_text: str) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    for line in raw_text.replace("\r\n", "\n").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if ":" in stripped:
            name, values_text = stripped.split(":", 1)
        elif "：" in stripped:
            name, values_text = stripped.split("：", 1)
        else:
            continue
        values = [parse_spec_value(value) for value in re_split_values(values_text) if value.strip()]
        values = [value for value in values if value["name"]]
        name = name.strip()
        if name and values:
            deduped = {}
            for value in values:
                deduped[value["name"]] = value
            groups.append({"name": name, "values": list(deduped.values())})
    return groups


def parse_spec_value(raw_value: str) -> dict[str, Any]:
    text = raw_value.strip()
    for separator in ("=", "＝"):
        if separator in text:
            name, price_text = text.rsplit(separator, 1)
            return {"name": name.strip(), "price": parse_optional_price(price_text)}
    return {"name": text, "price": None}


def parse_optional_price(value: str) -> float | None:
    cleaned = value.strip().replace("￥", "").replace("¥", "").replace(",", "")
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def re_split_values(values_text: str) -> list[str]:
    for separator in ("，", "、", "|", "/", "\t"):
        values_text = values_text.replace(separator, ",")
    return values_text.split(",")


def build_sku_combinations(groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    combinations = []
    value_lists = [group["values"] for group in groups]
    for combo in cartesian_product(*value_lists):
        spec_values = [
            {"name": group["name"], "value": value["name"], "price": value.get("price")}
            for group, value in zip(groups, combo)
        ]
        sku_name = " / ".join(value["name"] for value in combo)
        fixed_prices = [value.get("price") for value in combo if value.get("price") is not None]
        spec_key = json.dumps(spec_values, ensure_ascii=False, sort_keys=True)
        combinations.append(
            {
                "sku_name": sku_name,
                "spec_key": spec_key,
                "spec_values": spec_values,
                "price": fixed_prices[-1] if fixed_prices else None,
            }
        )
    return combinations


def duplicate_spec_groups(conn: sqlite3.Connection, source_product_id: int, target_product_id: int) -> None:
    groups = conn.execute(
        """
        SELECT * FROM product_spec_groups
        WHERE product_id = ?
        ORDER BY position ASC, id ASC
        """,
        (source_product_id,),
    ).fetchall()
    for group in groups:
        cur = conn.execute(
            """
            INSERT INTO product_spec_groups (product_id, spec_name, position)
            VALUES (?, ?, ?)
            """,
            (target_product_id, group["spec_name"], group["position"]),
        )
        new_group_id = int(cur.lastrowid)
        values = conn.execute(
            """
            SELECT * FROM product_spec_values
            WHERE group_id = ?
            ORDER BY position ASC, id ASC
            """,
            (group["id"],),
        ).fetchall()
        for value in values:
            conn.execute(
                """
                INSERT INTO product_spec_values (group_id, value_name, price, position, image_path)
                VALUES (?, ?, ?, ?, ?)
                """,
                (new_group_id, value["value_name"], value["price"], value["position"], value["image_path"]),
            )


def get_sku(product_id: int, sku_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM product_skus WHERE product_id = ? AND id = ?",
            (product_id, sku_id),
        ).fetchone()
    return dict(row) if row else None


def create_sku(
    product_id: int,
    sku_name: str,
    price: float,
    stock: int,
    image_path: str = "",
    is_default: bool = False,
    remark: str = "",
) -> int:
    with get_connection() as conn:
        if is_default:
            conn.execute("UPDATE product_skus SET is_default = 0 WHERE product_id = ?", (product_id,))
        cur = conn.execute(
            """
            INSERT INTO product_skus (
                product_id, sku_name, price, stock, image_path, is_default, remark
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (product_id, sku_name, price, stock, image_path, 1 if is_default else 0, remark),
        )
        return int(cur.lastrowid)


def update_sku(
    product_id: int,
    sku_id: int,
    sku_name: str,
    price: float,
    stock: int,
    image_path: str = "",
    is_default: bool = False,
    remark: str = "",
) -> None:
    with get_connection() as conn:
        if is_default:
            conn.execute(
                "UPDATE product_skus SET is_default = 0 WHERE product_id = ? AND id != ?",
                (product_id, sku_id),
            )
        conn.execute(
            """
            UPDATE product_skus
            SET sku_name = ?, price = ?, stock = ?, image_path = ?,
                is_default = ?, remark = ?, updated_at = CURRENT_TIMESTAMP
            WHERE product_id = ? AND id = ?
            """,
            (
                sku_name,
                price,
                stock,
                image_path,
                1 if is_default else 0,
                remark,
                product_id,
                sku_id,
            ),
        )


def bulk_update_skus(
    product_id: int,
    sku_ids: list[int],
    *,
    price: float | None = None,
    stock: int | None = None,
) -> int:
    if not sku_ids or (price is None and stock is None):
        return 0
    assignments = []
    values: list[Any] = []
    if price is not None:
        assignments.append("price = ?")
        values.append(max(float(price), 0))
    if stock is not None:
        assignments.append("stock = ?")
        values.append(max(int(stock), 0))
    assignments.append("updated_at = CURRENT_TIMESTAMP")
    placeholders = ",".join("?" for _ in sku_ids)
    with get_connection() as conn:
        cursor = conn.execute(
            f"""
            UPDATE product_skus
            SET {', '.join(assignments)}
            WHERE product_id = ? AND id IN ({placeholders})
            """,
            (*values, product_id, *sku_ids),
        )
        return int(cursor.rowcount)


def delete_sku(product_id: int, sku_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM product_skus WHERE product_id = ? AND id = ?",
            (product_id, sku_id),
        )


def update_ai_copy(product_id: int, ai_title: str, ai_description: str) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE products
            SET ai_title = ?, ai_description = ?, copy_status = 'ai_generated',
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (ai_title, ai_description, product_id),
        )


def adopt_ai_copy(product_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE products
            SET manual_title = ai_title,
                manual_description = ai_description,
                xianyu_title = ai_title,
                description = ai_description,
                copy_status = 'ai_adopted',
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (product_id,),
        )


def clear_ai_copy(product_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE products
            SET ai_title = '',
                ai_description = '',
                copy_status = 'manual',
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (product_id,),
        )


def ensure_default_templates(conn: sqlite3.Connection) -> None:
    for key, content in DEFAULT_TEMPLATES.items():
        conn.execute(
            """
            INSERT OR IGNORE INTO copy_templates (key, content)
            VALUES (?, ?)
            """,
            (key, content),
        )


def get_copy_templates() -> dict[str, str]:
    with get_connection() as conn:
        rows = conn.execute("SELECT key, content FROM copy_templates").fetchall()
    templates = dict(DEFAULT_TEMPLATES)
    templates.update({row["key"]: row["content"] for row in rows})
    return templates


def update_copy_templates(templates: dict[str, str]) -> None:
    with get_connection() as conn:
        for key in DEFAULT_TEMPLATES:
            conn.execute(
                """
                INSERT INTO copy_templates (key, content, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(key) DO UPDATE SET
                    content = excluded.content,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (key, templates.get(key, "")),
            )


def json_value(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value or "")
    except (json.JSONDecodeError, TypeError):
        return default


def create_xianyu_account(name: str, purpose: str = "both", xianyu_user_id: str = "") -> int:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("账号名称不能为空")
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO xianyu_accounts (name, xianyu_user_id, purpose, profile_key)
            VALUES (?, ?, ?, 'pending')
            """,
            (clean_name, xianyu_user_id.strip(), purpose if purpose in {"source", "target", "both"} else "both"),
        )
        account_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE xianyu_accounts SET profile_key = ? WHERE id = ?",
            (f"account-{account_id}", account_id),
        )
        return account_id


def list_xianyu_accounts() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM xianyu_accounts ORDER BY id ASC").fetchall()
    return [dict(row) for row in rows]


def get_xianyu_account(account_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM xianyu_accounts WHERE id = ?", (account_id,)).fetchone()
    return dict(row) if row else None


def update_account_login_status(
    account_id: int,
    status: str,
    xianyu_user_id: str = "",
) -> None:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE xianyu_accounts
            SET login_status = ?,
                xianyu_user_id = CASE WHEN ? != '' THEN ? ELSE xianyu_user_id END,
                last_verified_at = CASE WHEN ? = 'ready' THEN CURRENT_TIMESTAMP ELSE last_verified_at END,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (status, xianyu_user_id, xianyu_user_id, status, account_id),
        )


def create_collection_batch(source_account_id: int, detail_limit: int = 8) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO collection_batches (source_account_id, detail_limit) VALUES (?, ?)",
            (source_account_id, max(0, min(int(detail_limit), 10))),
        )
        return int(cur.lastrowid)


def get_collection_batch(batch_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT b.*, a.name AS source_account_name
            FROM collection_batches b
            JOIN xianyu_accounts a ON a.id = b.source_account_id
            WHERE b.id = ?
            """,
            (batch_id,),
        ).fetchone()
    return dict(row) if row else None


def list_collection_batches() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT b.*, a.name AS source_account_name
            FROM collection_batches b
            JOIN xianyu_accounts a ON a.id = b.source_account_id
            ORDER BY b.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def update_collection_batch(batch_id: int, **fields: Any) -> None:
    allowed = {
        "status", "current_page", "total_pages", "total_scanned", "eligible_count",
        "detail_limit",
        "excluded_no_stock_count", "excluded_special_count", "risk_count",
        "incomplete_count", "failed_count", "error_message", "started_at", "completed_at",
    }
    values = [(key, value) for key, value in fields.items() if key in allowed]
    if not values:
        return
    assignments = ", ".join(f"{key} = ?" for key, _ in values)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE collection_batches SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (*[value for _, value in values], batch_id),
        )


def upsert_collected_item(batch_id: int, source_account_id: int, item: dict[str, Any]) -> int:
    payload = {
        "source_url": item.get("source_url", ""),
        "title": item.get("title", ""),
        "description": item.get("description", ""),
        "price_min": float(item.get("price_min") or 0),
        "price_max": float(item.get("price_max") or item.get("price_min") or 0),
        "stock": item.get("stock"),
        "created_time": item.get("created_time", ""),
        "status": item.get("status", "eligible"),
        "exclusion_reason": item.get("exclusion_reason", ""),
        "risk_flags": json.dumps(item.get("risk_flags") or [], ensure_ascii=False),
        "missing_fields": json.dumps(item.get("missing_fields") or [], ensure_ascii=False),
        "image_paths": json.dumps(item.get("image_paths") or [], ensure_ascii=False),
        "spec_groups": json.dumps(item.get("spec_groups") or [], ensure_ascii=False),
        "sku_items": json.dumps(item.get("sku_items") or [], ensure_ascii=False),
        "publish_settings": json.dumps(item.get("publish_settings") or {}, ensure_ascii=False),
        "raw_snapshot": json.dumps(item.get("raw_snapshot") or item, ensure_ascii=False),
        "detail_error": item.get("detail_error", ""),
    }
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO collected_items (
                batch_id, source_account_id, source_item_id, source_url, title, description,
                price_min, price_max, stock, created_time, status, exclusion_reason,
                risk_flags, missing_fields, image_paths, spec_groups, sku_items,
                publish_settings, raw_snapshot, detail_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_account_id, source_item_id) DO UPDATE SET
                batch_id = excluded.batch_id,
                source_url = excluded.source_url,
                title = excluded.title,
                description = excluded.description,
                price_min = excluded.price_min,
                price_max = excluded.price_max,
                stock = excluded.stock,
                created_time = excluded.created_time,
                status = CASE
                    WHEN collected_items.imported_product_id IS NOT NULL AND excluded.status = 'eligible'
                    THEN 'imported'
                    ELSE excluded.status
                END,
                exclusion_reason = excluded.exclusion_reason,
                risk_flags = excluded.risk_flags,
                missing_fields = excluded.missing_fields,
                image_paths = excluded.image_paths,
                spec_groups = excluded.spec_groups,
                sku_items = excluded.sku_items,
                publish_settings = excluded.publish_settings,
                raw_snapshot = excluded.raw_snapshot,
                detail_error = excluded.detail_error,
                updated_at = CURRENT_TIMESTAMP
            """,
            (
                batch_id, source_account_id, str(item["source_item_id"]), payload["source_url"],
                payload["title"], payload["description"], payload["price_min"], payload["price_max"],
                payload["stock"], payload["created_time"], payload["status"],
                payload["exclusion_reason"], payload["risk_flags"], payload["missing_fields"],
                payload["image_paths"], payload["spec_groups"], payload["sku_items"],
                payload["publish_settings"], payload["raw_snapshot"], payload["detail_error"],
            ),
        )
        row = conn.execute(
            "SELECT id FROM collected_items WHERE source_account_id = ? AND source_item_id = ?",
            (source_account_id, str(item["source_item_id"])),
        ).fetchone()
        return int(row["id"])


def row_to_collected_item(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    for field, default in (
        ("risk_flags", []), ("missing_fields", []), ("image_paths", []),
        ("spec_groups", []), ("sku_items", []), ("publish_settings", {}),
        ("raw_snapshot", {}),
    ):
        item[field] = json_value(item.get(field), default)
    return item


def list_collected_items(batch_id: int, status: str = "") -> list[dict[str, Any]]:
    query = "SELECT * FROM collected_items WHERE batch_id = ?"
    params: list[Any] = [batch_id]
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY is_trial DESC, id ASC"
    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [row_to_collected_item(row) for row in rows]


def get_collected_item(item_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM collected_items WHERE id = ?", (item_id,)).fetchone()
    return row_to_collected_item(row) if row else None


def refresh_collection_batch_counts(batch_id: int) -> None:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS count FROM collected_items WHERE batch_id = ? GROUP BY status",
            (batch_id,),
        ).fetchall()
        counts = {row["status"]: int(row["count"]) for row in rows}
        total = sum(counts.values())
        conn.execute(
            """
            UPDATE collection_batches SET
                total_scanned = ?, eligible_count = ?, excluded_no_stock_count = ?,
                excluded_special_count = ?, risk_count = ?, incomplete_count = ?,
                failed_count = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                total, counts.get("eligible", 0) + counts.get("imported", 0),
                counts.get("excluded_no_stock", 0), counts.get("excluded_special", 0),
                counts.get("risk_quarantined", 0), counts.get("incomplete", 0),
                counts.get("failed", 0), batch_id,
            ),
        )


def apply_manual_selection_policy(batch_id: int) -> int:
    """Only keep exact 【专拍】 rows isolated; reopen previous automatic exclusions."""
    with get_connection() as conn:
        special = conn.execute(
            """
            UPDATE collected_items
            SET status = 'excluded_special', exclusion_reason = '标题包含【专拍】',
                is_trial = 0, updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = ? AND title LIKE '%【专拍】%' AND status != 'excluded_special'
            """,
            (batch_id,),
        ).rowcount
        no_stock = conn.execute(
            """
            UPDATE collected_items
            SET status = 'incomplete', exclusion_reason = '等待人工选择并采集详情',
                missing_fields = CASE WHEN missing_fields IN ('', '[]') THEN '["detail"]' ELSE missing_fields END,
                updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = ? AND status = 'excluded_no_stock' AND title NOT LIKE '%【专拍】%'
            """,
            (batch_id,),
        ).rowcount
        risk = conn.execute(
            """
            UPDATE collected_items
            SET status = CASE
                    WHEN missing_fields IN ('', '[]') AND description != '' AND image_paths != '[]'
                    THEN CASE WHEN imported_product_id IS NULL THEN 'eligible' ELSE 'imported' END
                    ELSE 'incomplete'
                END,
                exclusion_reason = '', updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = ? AND status = 'risk_quarantined' AND title NOT LIKE '%【专拍】%'
            """,
            (batch_id,),
        ).rowcount
    refresh_collection_batch_counts(batch_id)
    return int(special) + int(no_stock) + int(risk)


def set_trial_items(batch_id: int, item_ids: list[int] | None = None, limit: int = 8) -> list[int]:
    all_items = list_collected_items(batch_id)
    ready_items = [item for item in all_items if item["status"] in {"eligible", "imported"}]
    selectable_ids = {item["id"] for item in all_items if item["status"] != "excluded_special"}
    if item_ids is not None:
        selected = list(dict.fromkeys(item_id for item_id in item_ids if item_id in selectable_ids))
    else:
        ranked = sorted(
            ready_items,
            key=lambda item: (
                0 if len(item.get("sku_items") or []) > 1 else 1,
                -len(item.get("image_paths") or []),
                item["id"],
            ),
        )
        selected = [item["id"] for item in ranked[: max(5, min(limit, 10))]]
    with get_connection() as conn:
        conn.execute("UPDATE collected_items SET is_trial = 0 WHERE batch_id = ?", (batch_id,))
        for item_id in selected:
            conn.execute("UPDATE collected_items SET is_trial = 1 WHERE id = ?", (item_id,))
    return selected


def reset_trial_item_details(batch_id: int) -> int:
    """Clear derived detail data so the selected trial rows can be safely re-fetched."""
    with get_connection() as conn:
        cursor = conn.execute(
            """
            UPDATE collected_items
            SET status = 'incomplete',
                exclusion_reason = '等待详情重新采集',
                missing_fields = '["detail"]',
                image_paths = '[]',
                spec_groups = '[]',
                sku_items = '[]',
                publish_settings = '{}',
                raw_snapshot = '{}',
                detail_error = '',
                updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = ? AND is_trial = 1
            """,
            (batch_id,),
        )
        return int(cursor.rowcount)


def sync_collected_item_to_imported_product(item_id: int) -> bool:
    """Replace an already imported product with a freshly collected snapshot."""
    item = get_collected_item(item_id)
    if not item or not item.get("imported_product_id"):
        return False
    # Upsert deliberately preserves the `imported` state when a product already
    # exists, so validate the fresh snapshot by its screening fields instead.
    if item.get("status") not in {"eligible", "imported"}:
        return False
    if item.get("risk_flags") or item.get("missing_fields"):
        return False
    description = str(item.get("description") or "").strip()
    if not description or is_xianyu_platform_boilerplate(description):
        return False
    product_id = int(item["imported_product_id"])
    sku_items = item.get("sku_items") or []
    base_price = float(item.get("price_min") or (sku_items[0].get("price") if sku_items else 0) or 0)
    stock = int(item.get("stock") or sum(int(sku.get("stock") or 0) for sku in sku_items))
    settings = item.get("publish_settings") or {}
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE products
            SET name = ?, xianyu_title = '', manual_title = ?,
                manual_description = ?, ai_title = '', ai_description = '',
                copy_status = 'manual', category = ?, price = ?, stock = ?,
                description = ?, source_url = ?, source_snapshot_id = ?,
                publish_settings = ?, image_paths = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                item["title"], item["title"], description,
                str(settings.get("category") or ""), base_price, stock,
                description, item["source_url"], item["id"],
                json.dumps(settings, ensure_ascii=False),
                json.dumps(item.get("image_paths") or [], ensure_ascii=False),
                product_id,
            ),
        )
        conn.execute(
            "DELETE FROM product_spec_values WHERE group_id IN (SELECT id FROM product_spec_groups WHERE product_id = ?)",
            (product_id,),
        )
        conn.execute("DELETE FROM product_spec_groups WHERE product_id = ?", (product_id,))
        conn.execute("DELETE FROM product_skus WHERE product_id = ?", (product_id,))
    _insert_collected_specs(product_id, item.get("spec_groups") or [], sku_items)
    with get_connection() as conn:
        conn.execute(
            "UPDATE collected_items SET status = 'imported', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (item_id,),
        )
    refresh_collection_batch_counts(item["batch_id"])
    return True


def import_collected_item(item_id: int, trial: bool = False) -> tuple[int, bool]:
    item = get_collected_item(item_id)
    if not item:
        raise ValueError("采集商品不存在")
    if item["status"] not in {"eligible", "imported"}:
        raise ValueError("该采集商品当前不可导入")
    if item.get("imported_product_id"):
        # Re-import is also an explicit request to refresh the formal product
        # from the latest validated collection snapshot.
        sync_collected_item_to_imported_product(item_id)
        return int(item["imported_product_id"]), False
    description = str(item.get("description") or "").strip()
    if not description or is_xianyu_platform_boilerplate(description):
        raise ValueError("采集文案为空或命中了闲鱼平台默认介绍，禁止导入")

    with get_connection() as conn:
        existing = conn.execute(
            "SELECT id FROM products WHERE source_account_id = ? AND source_item_id = ?",
            (item["source_account_id"], item["source_item_id"]),
        ).fetchone()
    if existing:
        product_id = int(existing["id"])
        created = False
    else:
        sku_items = item.get("sku_items") or []
        base_price = float(item.get("price_min") or (sku_items[0].get("price") if sku_items else 0) or 0)
        product_id = create_product(
            name=item["title"],
            price=base_price,
            stock=int(item.get("stock") or sum(int(sku.get("stock") or 0) for sku in sku_items)),
            description=description,
            image_paths=item.get("image_paths") or [],
            manual_title=item["title"],
            manual_description=description,
            category=str((item.get("publish_settings") or {}).get("category") or ""),
            source_url=item["source_url"],
            source_account_id=item["source_account_id"],
            source_item_id=item["source_item_id"],
            import_batch_id=item["batch_id"],
            source_snapshot_id=item["id"],
            publish_settings=item.get("publish_settings") or {},
            import_status="trial" if trial else "imported",
            remark=f"从闲鱼账号批次 #{item['batch_id']} 恢复，原商品ID：{item['source_item_id']}",
        )
        created = True
        _insert_collected_specs(product_id, item.get("spec_groups") or [], sku_items)

    with get_connection() as conn:
        conn.execute(
            """
            UPDATE collected_items
            SET imported_product_id = ?, status = 'imported', updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (product_id, item_id),
        )
    # An earlier import may have created the product from an incomplete or
    # throttled snapshot. Linking an existing product must also refresh it from
    # the currently validated snapshot, otherwise publish still uses stale data.
    if not created:
        sync_collected_item_to_imported_product(item_id)
    refresh_collection_batch_counts(item["batch_id"])
    return product_id, created


def _insert_collected_specs(product_id: int, groups: list[dict[str, Any]], skus: list[dict[str, Any]]) -> None:
    with get_connection() as conn:
        for group_index, group in enumerate(groups):
            name = str(group.get("name") or group.get("spec_name") or "").strip()
            if not name:
                continue
            cur = conn.execute(
                "INSERT INTO product_spec_groups (product_id, spec_name, position) VALUES (?, ?, ?)",
                (product_id, name, group_index),
            )
            group_id = int(cur.lastrowid)
            for value_index, value in enumerate(group.get("values") or []):
                value_name = str(value.get("name") if isinstance(value, dict) else value).strip()
                image_path = str(value.get("image_path") or "") if isinstance(value, dict) else ""
                if value_name:
                    conn.execute(
                        """
                        INSERT INTO product_spec_values
                            (group_id, value_name, price, position, image_path)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (group_id, value_name, value.get("price") if isinstance(value, dict) else None, value_index, image_path),
                    )
        for index, sku in enumerate(skus):
            spec_values = sku.get("spec_values") or {}
            if isinstance(spec_values, dict):
                spec_values = [{"name": key, "value": value} for key, value in spec_values.items()]
            spec_key = "|".join(f"{entry.get('name')}={entry.get('value')}" for entry in spec_values)
            conn.execute(
                """
                INSERT INTO product_skus
                    (product_id, sku_name, price, stock, image_path, is_default, remark, spec_key, spec_values)
                VALUES (?, ?, ?, ?, ?, ?, '', ?, ?)
                """,
                (
                    product_id, str(sku.get("name") or sku.get("sku_name") or f"规格{index + 1}"),
                    float(sku.get("price") or 0), int(sku.get("stock") or 0),
                    str(sku.get("image_path") or ""), 1 if index == 0 else 0,
                    spec_key, json.dumps(spec_values, ensure_ascii=False),
                ),
            )


def create_publish_job(product_id: int, target_account_id: int) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO publish_jobs (product_id, target_account_id) VALUES (?, ?)",
            (product_id, target_account_id),
        )
        return int(cur.lastrowid)


def update_publish_job(job_id: int, status: str, verification: dict[str, Any] | None = None, error: str = "") -> None:
    verification_payload = verification or {}
    target_item_id = str(verification_payload.get("target_item_id") or "")
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE publish_jobs
            SET status = ?, verification = ?, error_message = ?,
                target_item_id = CASE WHEN ? != '' THEN ? ELSE target_item_id END,
                started_at = CASE WHEN started_at IS NULL THEN CURRENT_TIMESTAMP ELSE started_at END,
                completed_at = CASE WHEN ? IN ('published', 'failed') THEN CURRENT_TIMESTAMP ELSE completed_at END,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                status,
                json.dumps(verification_payload, ensure_ascii=False),
                error,
                target_item_id,
                target_item_id,
                status,
                job_id,
            ),
        )


def list_publish_jobs(product_id: int | None = None) -> list[dict[str, Any]]:
    query = """
        SELECT j.*, p.name AS product_name, a.name AS target_account_name
        FROM publish_jobs j
        JOIN products p ON p.id = j.product_id
        JOIN xianyu_accounts a ON a.id = j.target_account_id
    """
    params: tuple[Any, ...] = ()
    if product_id is not None:
        query += " WHERE j.product_id = ?"
        params = (product_id,)
    query += " ORDER BY j.id DESC"
    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    result = []
    for row in rows:
        job = dict(row)
        job["verification"] = json_value(job.get("verification"), {})
        result.append(job)
    return result


def get_publish_job(job_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM publish_jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        return None
    job = dict(row)
    job["verification"] = json_value(job.get("verification"), {})
    return job


def batch_trial_gate(batch_id: int) -> tuple[bool, str]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT id, imported_product_id
            FROM collected_items
            WHERE batch_id = ? AND is_trial = 1
            ORDER BY id
            """,
            (batch_id,),
        ).fetchall()
        if len(rows) < 5 or len(rows) > 10:
            return False, "请先选择 5–10 条试验商品"
        if any(row["imported_product_id"] is None for row in rows):
            return False, "请先导入全部试验商品"
        for row in rows:
            published = conn.execute(
                """
                SELECT 1 FROM publish_jobs
                WHERE product_id = ? AND status = 'published'
                LIMIT 1
                """,
                (row["imported_product_id"],),
            ).fetchone()
            if not published:
                return False, "所有试验商品均确认发布成功后才能全量导入"
    return True, ""
