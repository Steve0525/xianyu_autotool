from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from .draft_builder import build_drafts, load_fixture
    from .dry_run_writer import build_official_dry_run, print_json
    from .schema_mapper import read_schema_map
    from .sku_matcher import SkuMatcher, load_live_sku_records, sku_records_from_fixture
except ImportError:
    from ai_inventory.draft_builder import build_drafts, load_fixture
    from ai_inventory.dry_run_writer import build_official_dry_run, print_json
    from ai_inventory.schema_mapper import read_schema_map
    from ai_inventory.sku_matcher import SkuMatcher, load_live_sku_records, sku_records_from_fixture


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build AI purchase inbound drafts and official dry-run payloads.")
    parser.add_argument("--fixture", help="Path to simulated AI recognition JSON.")
    parser.add_argument("--dry-run", action="store_true", help="Generate official write payloads without writing Feishu.")
    parser.add_argument("--live-sku", action="store_true", help="Read SKU candidates from official Feishu SKU table.")
    parser.add_argument("--schema-map", action="store_true", help="Print read-only Feishu field name to field_id map.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.schema_map:
        print_json(read_schema_map(include_ai_tables=True))
        if not args.fixture:
            return
    if not args.fixture:
        raise SystemExit("--fixture is required unless only --schema-map is used")

    task, fixture_data = load_fixture(args.fixture)
    sku_records = load_live_sku_records() if args.live_sku else sku_records_from_fixture(fixture_data)
    matcher = SkuMatcher(sku_records)
    drafts = build_drafts(task, matcher)
    apply_draft_overrides(drafts.inbound_drafts, fixture_data.get("draft_overrides", {}))
    existing_keys = fixture_data.get("existing_official_keys", {})
    dry_run = build_official_dry_run(drafts, existing_keys=existing_keys) if args.dry_run else None

    result = {
        "fixture": str(Path(args.fixture)),
        "sku_source": "live_feishu" if args.live_sku else "fixture",
        "recognized_lines": len(task.items),
        "match_results": [
            {
                "line_no": draft["小票行号"],
                "recognized_name": draft["AI识别商品名"],
                "recommended_sku": draft["推荐SKU"],
                "candidate_skus": draft["SKU候选"],
                "match_score": draft["SKU匹配分数"],
                "match_status": draft["SKU匹配状态"],
                "match_reason": draft["SKU匹配理由"],
            }
            for draft in drafts.inbound_drafts
        ],
        "ai_inbound_draft_count": len(drafts.inbound_drafts),
        "ai_sku_draft_count": len(drafts.sku_drafts),
        "ai_exception_count": len(drafts.exceptions),
        "ai_inbound_draft_payloads": drafts.inbound_drafts,
        "ai_sku_draft_payloads": drafts.sku_drafts,
        "ai_exception_payloads": [exception.to_payload() for exception in drafts.exceptions],
        "dry_run": dry_run,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


def apply_draft_overrides(inbound_drafts: list[dict], overrides: dict) -> None:
    for draft in inbound_drafts:
        line_override = overrides.get(str(draft.get("小票行号"))) or overrides.get(draft.get("小票行号"))
        if line_override:
            draft.update(line_override)


if __name__ == "__main__":
    main()
