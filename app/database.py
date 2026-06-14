from __future__ import annotations

import json
import sqlite3
from itertools import product as cartesian_product
from pathlib import Path
from typing import Any

from .ai_copy import DEFAULT_TEMPLATES


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "products.db"


def get_connection() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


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


def row_to_product(row: sqlite3.Row) -> dict[str, Any]:
    product = dict(row)
    try:
        product["image_paths"] = json.loads(product.get("image_paths") or "[]")
    except json.JSONDecodeError:
        product["image_paths"] = []
    return product


def list_products() -> list[dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM products ORDER BY id DESC").fetchall()
    return [row_to_product(row) for row in rows]


def get_product(product_id: int) -> dict[str, Any] | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    return row_to_product(row) if row else None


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
                source_url,
                image_paths
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                stock, description, after_sale, shipping_note, source_url, image_paths
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
