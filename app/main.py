from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .ai_copy import CopyInput, TEMPLATE_VARIABLES, generate_copy
from .database import (
    adopt_ai_copy,
    apply_manual_selection_policy,
    batch_trial_gate,
    bulk_update_skus,
    bulk_set_activity_items_approved,
    clear_ai_copy,
    create_activity_batch,
    create_activity_item,
    create_collection_batch,
    create_publish_job,
    create_sku,
    create_product,
    create_xianyu_account,
    delete_product,
    delete_sku,
    duplicate_product,
    find_activity_generated_product_by_signature,
    get_copy_templates,
    get_activity_batch,
    get_activity_batch_by_token,
    get_collection_batch,
    get_collected_item,
    get_product,
    get_publish_job,
    get_sku,
    get_xianyu_account,
    import_collected_item,
    add_activity_image,
    list_activity_batches,
    list_activity_generated_product_ids,
    list_activity_generated_products,
    list_activity_images,
    list_activity_items,
    init_db,
    list_collected_items,
    list_collection_batches,
    list_publish_jobs,
    list_spec_groups,
    list_products,
    list_skus,
    list_xianyu_accounts,
    mark_activity_items_needs_review,
    save_spec_groups_from_text,
    mark_activity_items_imported,
    replace_activity_items,
    reset_trial_item_details,
    set_trial_items,
    spec_groups_to_text,
    update_ai_copy,
    update_activity_batch,
    update_activity_item,
    update_activity_item_names,
    update_activity_suggested_prices,
    update_copy_templates,
    update_collection_batch,
    update_product,
    update_publish_job,
    update_sku,
)
from .importers import copy_import_images, parse_product_text, parse_sku_price_text
from .services.copywriter import generate_xianyu_copy
from .services.activity_builder import (
    PricingRule,
    analyze_activity_images,
    build_chatgpt_activity_batches,
    build_chatgpt_activity_prompt,
    chatgpt_image_filename,
    normalize_activity_item_name,
    parse_chatgpt_activity_payload,
    parse_chatgpt_activity_result,
    suggest_price,
)
from .services.activity_images import build_activity_listing_images
from .services.publish_draft import build_publish_draft
from .services.xianyu_source import XianyuSourceError, import_xianyu_source
from .xianyu_launcher import LOG_PATH, launch_xianyu_worker
from .xianyu_account_launcher import launch_account_browser
from .xianyu_collection_launcher import launch_collection_worker


BASE_DIR = Path(__file__).resolve().parent.parent
UPLOAD_DIR = BASE_DIR / "uploads"

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="闲鱼商品上架工具 MVP")
templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "app" / "static")), name="static")
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")


@app.on_event("startup")
def on_startup() -> None:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    init_db()


def latest_activity_generated_products(batch_id: int, include_publish_status: bool = False) -> list[dict]:
    records = list_activity_generated_products(batch_id)
    if not records:
        return []

    latest_signature = str(records[0].get("draft_signature") or "").strip()
    if latest_signature:
        selected_records = [
            record
            for record in records
            if str(record.get("draft_signature") or "").strip() == latest_signature
        ]
    else:
        product_candidates: list[tuple[str, int, dict]] = []
        for record in records:
            product = get_product(int(record["product_id"]))
            if not product:
                continue
            product_candidates.append(
                (
                    str(product.get("created_at") or record.get("created_at") or ""),
                    int(product["id"]),
                    record,
                )
            )
        if not product_candidates:
            return []
        selected_records = [max(product_candidates, key=lambda item: (item[0], item[1]))[2]]

    products: list[dict] = []
    for record in selected_records:
        product_id = int(record["product_id"])
        product = get_product(product_id)
        if not product:
            continue
        product["skus"] = list_skus(product_id)
        product["generated_record"] = record
        if include_publish_status:
            jobs = list_publish_jobs(product_id)
            published_job = next(
                (job for job in jobs if str(job.get("target_item_id") or "").strip()),
                None,
            )
            product["xianyu_item_id"] = (
                str(published_job["target_item_id"]).strip() if published_job else ""
            )
            product["xianyu_url"] = (
                f"https://www.goofish.com/item?id={product['xianyu_item_id']}&categoryId=0"
                if product["xianyu_item_id"]
                else ""
            )
        products.append(product)
    return products


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "product_list.html",
        {"request": request, "products": list_products(), "message": request.query_params.get("message")},
    )


@app.get("/activities", response_class=HTMLResponse)
def activities_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "activities.html",
        {
            "request": request,
            "batches": list_activity_batches(),
            "message": request.query_params.get("message"),
        },
    )


@app.post("/activities")
def create_activity_action(
    name: str = Form(...),
    event_name: str = Form(""),
    ip_name: str = Form(""),
    notes: str = Form(""),
    markup_percent: float = Form(0),
    fixed_fee: float = Form(10),
    shipping_fee: float = Form(0),
    round_to: float = Form(1),
    group_mode: str = Form("merged"),
    generate_full_catalog: str | None = Form(default="1"),
    generate_actual_stock: str | None = Form(default=None),
) -> RedirectResponse:
    full_catalog = generate_full_catalog == "1"
    actual_stock = generate_actual_stock == "1"
    if not full_catalog and not actual_stock:
        full_catalog = True
    batch_id = create_activity_batch(
        name=name,
        event_name=event_name,
        ip_name=ip_name,
        notes=notes,
        markup_rate=max(markup_percent, 0) / 100,
        fixed_fee=fixed_fee,
        shipping_fee=shipping_fee,
        round_to=round_to,
        group_mode=group_mode,
        generate_full_catalog=full_catalog,
        generate_actual_stock=actual_stock,
    )
    return RedirectResponse(
        f"/activities/{batch_id}?{urlencode({'message': '活动批次已创建，请上传图片'})}",
        status_code=303,
    )


@app.get("/activities/{batch_id}", response_class=HTMLResponse)
def activity_detail(request: Request, batch_id: int) -> HTMLResponse:
    batch = get_activity_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="活动批次不存在")
    images = list_activity_images(batch_id)
    image_map = {image["id"]: image for image in images}
    items = list_activity_items(batch_id)
    for item in items:
        item["source_images"] = [
            image_map[image_id]
            for image_id in item.get("source_image_ids") or []
            if image_id in image_map
        ]
        item["sku_images"] = [
            image_map[image_id]
            for image_id in item.get("sku_image_ids") or []
            if image_id in image_map
        ]
    review_groups: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        review_groups[str(item.get("group_name") or "全部商品")].append(item)
    rule = activity_pricing_rule(batch)
    chatgpt_batches = build_chatgpt_activity_batches(
        images,
        event_name=batch["event_name"],
        ip_name=batch["ip_name"],
        notes=batch["notes"],
        group_mode=batch.get("group_mode") or "merged",
    )
    generated_products = latest_activity_generated_products(batch_id, include_publish_status=True)
    return templates.TemplateResponse(
        "activity_detail.html",
        {
            "request": request,
            "batch": batch,
            "images": images,
            "product_image_count": sum(image["image_kind"] in {"product", "gallery"} for image in images),
            "sku_images": [image for image in images if image["image_kind"] == "sku"],
            "items": items,
            "review_groups": review_groups,
            "pricing_rule": rule,
            "chatgpt_batches": chatgpt_batches,
            "generated_products": generated_products,
            "offer_url": str(request.url_for("activity_offer", share_token=batch["share_token"])),
            "message": request.query_params.get("message"),
        },
    )


@app.post("/activities/{batch_id}/settings")
def update_activity_settings_action(
    batch_id: int,
    name: str = Form(...),
    event_name: str = Form(""),
    ip_name: str = Form(""),
    notes: str = Form(""),
    markup_percent: float = Form(0),
    fixed_fee: float = Form(10),
    shipping_fee: float = Form(0),
    round_to: float = Form(1),
    group_mode: str = Form("merged"),
    generate_full_catalog: str | None = Form(default=None),
    generate_actual_stock: str | None = Form(default=None),
) -> RedirectResponse:
    batch = get_activity_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="活动批次不存在")
    rule = PricingRule(
        markup_rate=max(markup_percent, 0) / 100,
        fixed_fee=max(fixed_fee, 0),
        shipping_fee=max(shipping_fee, 0),
        round_to=max(round_to, 0.01),
    )
    full_catalog = generate_full_catalog == "1"
    actual_stock = generate_actual_stock == "1"
    if not full_catalog and not actual_stock:
        full_catalog = True
    update_activity_batch(
        batch_id,
        name=name,
        event_name=event_name,
        ip_name=ip_name,
        notes=notes,
        markup_rate=rule.markup_rate,
        fixed_fee=rule.fixed_fee,
        shipping_fee=rule.shipping_fee,
        round_to=rule.round_to,
        group_mode=group_mode,
        generate_full_catalog=full_catalog,
        generate_actual_stock=actual_stock,
    )
    prices = {
        item["id"]: suggest_price(
            item["original_price"],
            rule,
            item.get("component_count", 1),
        )
        for item in list_activity_items(batch_id)
        if not item.get("imported_product_id")
    }
    update_activity_suggested_prices(batch_id, prices)
    return activity_redirect(batch_id, "活动资料和定价规则已保存，未导入商品已重新报价")


@app.post("/activities/{batch_id}/images")
async def upload_activity_images_action(
    batch_id: int,
    product_images: list[UploadFile] = File(default=[]),
    reference_images: list[UploadFile] = File(default=[]),
    sku_images: list[UploadFile] = File(default=[]),
) -> RedirectResponse:
    if not get_activity_batch(batch_id):
        raise HTTPException(status_code=404, detail="活动批次不存在")
    saved = 0
    for image_kind, uploads in (("gallery", product_images), ("reference", reference_images), ("sku", sku_images)):
        for upload in uploads:
            original_filename = upload.filename or ""
            path = await save_optional_upload(upload)
            if not path:
                continue
            add_activity_image(batch_id, path, image_kind, original_filename)
            saved += 1
    return activity_redirect(batch_id, f"已上传 {saved} 张图片")


@app.post("/activities/{batch_id}/analyze")
def analyze_activity_action(batch_id: int) -> RedirectResponse:
    batch = get_activity_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="活动批次不存在")
    images = list_activity_images(batch_id)
    for image in images:
        image["absolute_path"] = str(BASE_DIR / str(image["image_path"]).lstrip("/"))
    try:
        extracted = analyze_activity_images(
            images=images,
            event_name=batch["event_name"],
            ip_name=batch["ip_name"],
            notes=batch["notes"],
            group_mode=batch.get("group_mode") or "merged",
        )
        save_activity_extracted_items(batch, extracted)
    except Exception as exc:
        update_activity_batch(
            batch_id,
            name=batch["name"],
            event_name=batch["event_name"],
            ip_name=batch["ip_name"],
            notes=batch["notes"],
            markup_rate=batch["markup_rate"],
            fixed_fee=batch["fixed_fee"],
            shipping_fee=batch["shipping_fee"],
            round_to=batch["round_to"],
            analysis_error=str(exc),
        )
        return activity_redirect(batch_id, f"识图失败：{str(exc) or repr(exc)}")
    return activity_redirect(batch_id, f"识别完成，生成 {len(extracted)} 条待审核明细")


@app.get("/activities/{batch_id}/chatgpt-package")
def download_activity_chatgpt_package(batch_id: int) -> StreamingResponse:
    batch = get_activity_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="活动批次不存在")
    images = list_activity_images(batch_id)
    if not images:
        raise HTTPException(status_code=400, detail="请先上传图片")
    chatgpt_batches = build_chatgpt_activity_batches(
        images,
        event_name=batch["event_name"],
        ip_name=batch["ip_name"],
        notes=batch["notes"],
        group_mode=batch.get("group_mode") or "merged",
    )
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        if len(chatgpt_batches) == 1:
            output.writestr("ChatGPT识图提示词.txt", chatgpt_batches[0]["prompt"])
        else:
            output.writestr(
                "使用说明.txt",
                "请按批次编号顺序，在同一个 ChatGPT 对话中依次发送。\n"
                "每一批都上传该批 images 文件夹内的全部图片，并粘贴该批提示词。\n"
                "前几批只会确认已记录；最后一批会返回完整 JSON，请将它粘贴回工具导入。\n",
            )
        for chatgpt_batch in chatgpt_batches:
            if len(chatgpt_batches) == 1:
                image_prefix = "images"
            else:
                batch_prefix = f"批次{chatgpt_batch['number']:02d}"
                image_prefix = f"{batch_prefix}/images"
                output.writestr(f"{batch_prefix}/提示词.txt", chatgpt_batch["prompt"])
            for image in chatgpt_batch["images"]:
                source = BASE_DIR / str(image["image_path"]).lstrip("/\\")
                if not source.exists():
                    source = UPLOAD_DIR / Path(str(image["image_path"])).name
                if source.exists():
                    output.write(source, f"{image_prefix}/{chatgpt_image_filename(image)}")
    archive.seek(0)
    return StreamingResponse(
        archive,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="activity-chatgpt-{batch_id}.zip"',
        },
    )


@app.post("/activities/{batch_id}/chatgpt-import")
def import_activity_chatgpt_result_action(
    batch_id: int,
    chatgpt_result: str = Form(...),
) -> RedirectResponse:
    batch = get_activity_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="活动批次不存在")
    images = list_activity_images(batch_id)
    valid_image_ids = {int(image["id"]) for image in images}
    try:
        payload = parse_chatgpt_activity_payload(chatgpt_result, valid_image_ids)
        extracted = payload["items"]
        save_activity_extracted_items(batch, extracted)
    except Exception as exc:
        update_activity_batch(
            batch_id,
            name=batch["name"],
            event_name=batch["event_name"],
            ip_name=batch["ip_name"],
            notes=batch["notes"],
            markup_rate=batch["markup_rate"],
            fixed_fee=batch["fixed_fee"],
            shipping_fee=batch["shipping_fee"],
            round_to=batch["round_to"],
            analysis_error=str(exc),
        )
        return activity_redirect(batch_id, f"导入 ChatGPT 结果失败：{str(exc) or repr(exc)}")
    return activity_redirect(batch_id, f"已导入 ChatGPT 结果，生成 {len(extracted)} 条待审核明细")


@app.post("/activities/{batch_id}/items")
def create_activity_item_action(
    batch_id: int,
    series_name: str = Form(...),
    item_name: str = Form(...),
    suggested_price: float = Form(0),
) -> RedirectResponse:
    if not get_activity_batch(batch_id):
        raise HTTPException(status_code=404, detail="活动批次不存在")
    create_activity_item(batch_id, series_name, item_name, suggested_price)
    return activity_redirect(batch_id, "已新增一条手工待审核明细")


@app.post("/activities/{batch_id}/items/{item_id}")
def update_activity_item_action(
    batch_id: int,
    item_id: int,
    request: Request,
    series_name: str = Form(...),
    item_name: str = Form(...),
    character_name: str = Form(""),
    product_type: str = Form(""),
    spec_name: str = Form("款式"),
    original_price: float = Form(0),
    suggested_price: float = Form(0),
    stock: int = Form(1),
    component_count: int = Form(1),
    group_name: str = Form("全部商品"),
    sku_image_id: int = Form(0),
    evidence: str = Form(""),
    approved: str | None = Form(default=None),
) -> Response:
    if not get_activity_batch(batch_id):
        raise HTTPException(status_code=404, detail="活动批次不存在")
    is_async = request.headers.get("x-requested-with") == "XMLHttpRequest"
    if approved == "1" and suggested_price <= 0:
        if is_async:
            return JSONResponse(
                {"ok": False, "message": "建议报价必须大于 0，才能确认加入报价页"},
                status_code=422,
            )
        return activity_redirect(
            batch_id,
            "建议报价必须大于 0，才能确认加入报价页",
            fragment=f"activity-item-{item_id}",
        )
    update_activity_item(
        item_id,
        batch_id,
        series_name=series_name,
        item_name=item_name,
        character_name=character_name,
        product_type=product_type,
        spec_name=spec_name,
        original_price=original_price,
        suggested_price=suggested_price,
        stock=stock,
        component_count=component_count,
        group_name=group_name,
        sku_image_ids=[sku_image_id] if sku_image_id > 0 else [],
        evidence=evidence,
        approved=approved == "1",
    )
    if is_async:
        return JSONResponse(
            {
                "ok": True,
                "message": f"商品草稿 #{item_id} 已保存",
                "item_id": item_id,
                "item_name": item_name.strip(),
            }
        )
    return activity_redirect(
        batch_id,
        f"商品草稿 #{item_id} 已保存",
        fragment=f"activity-item-{item_id}",
    )


@app.post("/activities/{batch_id}/items-bulk-update")
async def bulk_update_activity_items_action(
    batch_id: int,
    request: Request,
) -> RedirectResponse:
    if not get_activity_batch(batch_id):
        raise HTTPException(status_code=404, detail="活动批次不存在")
    form = await request.form()
    item_ids = [
        int(item_id)
        for item_id in form.getlist("item_ids")
        if str(item_id).strip().isdigit()
    ]
    approved_ids = {
        int(item_id)
        for item_id in form.getlist("approved_item_ids")
        if str(item_id).strip().isdigit()
    }

    updated = 0
    blocked = 0
    for item_id in item_ids:
        prefix = f"item_{item_id}_"

        def field(name: str, default: str = "") -> str:
            return str(form.get(prefix + name, default)).strip()

        def number(name: str, default: float = 0) -> float:
            try:
                return float(field(name, str(default)) or default)
            except ValueError:
                return default

        def integer(name: str, default: int = 0) -> int:
            try:
                return int(float(field(name, str(default)) or default))
            except ValueError:
                return default

        approved = item_id in approved_ids
        suggested_price = number("suggested_price")
        if approved and suggested_price <= 0:
            approved = False
            blocked += 1
        update_activity_item(
            item_id,
            batch_id,
            series_name=field("series_name"),
            item_name=field("item_name"),
            character_name=field("character_name"),
            product_type=field("product_type"),
            spec_name=field("spec_name", "商品类型") or "商品类型",
            original_price=number("original_price"),
            suggested_price=suggested_price,
            stock=integer("stock", 1),
            component_count=integer("component_count", 1),
            group_name=field("group_name", "全部商品") or "全部商品",
            sku_image_ids=(
                [integer("sku_image_id")]
                if integer("sku_image_id") > 0
                else []
            ),
            evidence=field("evidence"),
            approved=approved,
        )
        updated += 1

    blocked_note = f"；{blocked} 条因报价为 0 未确认" if blocked else ""
    return activity_redirect(
        batch_id,
        f"已批量保存 {updated} 条待审核明细{blocked_note}",
        fragment="activity-drafts",
    )


@app.post("/activities/{batch_id}/complete-item-names")
def complete_activity_item_names_action(batch_id: int) -> RedirectResponse:
    if not get_activity_batch(batch_id):
        raise HTTPException(status_code=404, detail="活动批次不存在")
    items = list_activity_items(batch_id)
    names = {
        int(item["id"]): normalize_activity_item_name(
            item.get("series_name", ""),
            item["item_name"],
            item.get("character_name", ""),
            item.get("product_type", ""),
            item.get("component_count", 1),
        )
        for item in items
        if not item.get("imported_product_id")
    }
    changed = sum(
        names.get(int(item["id"]), item["item_name"]) != item["item_name"]
        for item in items
    )
    update_activity_item_names(batch_id, names)
    return activity_redirect(batch_id, f"已补全 {changed} 个款式名称，并统一规格名为“商品类型”")


@app.post("/activities/{batch_id}/items-bulk-approval")
def bulk_approve_activity_items_action(
    batch_id: int,
    approval_action: str = Form(...),
) -> RedirectResponse:
    if not get_activity_batch(batch_id):
        raise HTTPException(status_code=404, detail="活动批次不存在")
    approve = approval_action == "approve_ready"
    changed = bulk_set_activity_items_approved(
        batch_id,
        approved=approve,
        only_ready=approve,
    )
    if approve:
        return activity_redirect(
            batch_id,
            f"已批量确认 {changed} 条可用待审核明细；有复核标记或报价为 0 的条目已保留未确认",
            fragment="activity-drafts",
        )
    return activity_redirect(
        batch_id,
        f"已取消 {changed} 条待审核明细的确认状态",
        fragment="activity-drafts",
    )


@app.post("/activities/{batch_id}/import")
def import_activity_items_action(
    batch_id: int,
    group_mode: str = Form(""),
    listing_source_mode: str = Form(""),
    merged_product_name: str = Form(""),
) -> RedirectResponse:
    batch = get_activity_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="活动批次不存在")
    items = list_activity_items(batch_id, approved_only=True)
    if not items:
        return activity_redirect(batch_id, "没有已确认商品，请先确认至少一条商品资料")
    images = {image["id"]: image for image in list_activity_images(batch_id)}
    requested_mode = group_mode or str(batch.get("group_mode") or "merged")
    mode = "by_category" if requested_mode in {"by_category", "by_series"} else "merged"
    if listing_source_mode:
        source_mode = "actual_photo" if listing_source_mode == "actual_photo" else "sku_reference"
    else:
        source_mode = "sku_reference" if batch.get("generate_full_catalog", 1) else "actual_photo"

    skipped_by_photo_match = 0
    if source_mode == "actual_photo":
        matched_items = [
            item
            for item in items
            if activity_item_has_product_image(item, images)
            or is_activity_bonus_item(item)
            or activity_blind_listing_kind(item)
        ]
        skipped_by_photo_match = len(items) - len(matched_items)
        items = matched_items
        if not items:
            return activity_redirect(
                batch_id,
                "按实物照片匹配时，没有找到可生成的已确认商品；请先关联实拍图，或切换为按完整 SKU 图生成",
            )

    grouped: dict[str, list[dict]] = defaultdict(list)
    if mode == "merged":
        product_name = merged_product_name.strip() or f"{batch['name']}周边合集"
        for item in items:
            grouped[product_name].append(item)
    else:
        for item in items:
            group_name = str(item.get("group_name") or "").strip()
            if not group_name or group_name == "全部商品":
                group_name = str(item.get("product_type") or item.get("series_name") or "其他商品").strip()
            grouped[group_name].append(item)

    sku_names_by_group: dict[str, dict[int, str]] = {}
    for group_name, group_items in grouped.items():
        sku_names = build_activity_listing_sku_names(group_items)
        issues = activity_sku_name_issues(group_items, sku_names=sku_names)
        if issues:
            mark_activity_items_needs_review(batch_id, list(issues))
            issue_text = "；".join(
                f"#{item_id} {message}" for item_id, message in issues.items()
            )
            return activity_redirect(
                batch_id,
                f"规格名称需要人工处理：{issue_text}。请修改后重新确认",
            )
        sku_names_by_group[group_name] = sku_names

    created = 0
    duplicated = 0
    for series_name, series_items in grouped.items():
        sku_names = sku_names_by_group[series_name]
        selected_actual_ids = activity_listing_image_ids(
            source_mode,
            mode,
            series_items,
            images,
        )
        image_paths = build_activity_listing_images(
            batch_id,
            list(images.values()),
            UPLOAD_DIR,
            selected_actual_ids,
        )
        if not image_paths:
            return activity_redirect(batch_id, f"系列“{series_name}”没有实拍图，无法生成可发布商品")
        variants = "\n".join(dict.fromkeys(sku_names[int(item["id"])] for item in series_items))
        title = build_activity_listing_title(batch, series_name, series_items)
        description = build_activity_publish_description(batch, title)
        first = series_items[0]
        spec_name = "商品类型"
        unique_sku_names = list(dict.fromkeys(sku_names[int(item["id"])] for item in series_items))
        product_price = min(item["suggested_price"] for item in series_items)
        product_stock = sum(item["stock"] for item in series_items)
        draft_signature = activity_product_signature_text(
            group_mode=mode,
            source_mode=source_mode,
            name=series_name,
            title=title,
            description=description,
            variants=variants,
            price=product_price,
            stock=product_stock,
            spec_names=unique_sku_names,
        )
        spec_text = f"{spec_name}: " + ", ".join(
            f"{format_spec_text_value(sku_name)}={activity_sku_price_for_name(series_items, sku_names, sku_name):g}"
            for sku_name in unique_sku_names
        )
        duplicate_product_id = find_duplicate_activity_product(
            batch_id=batch_id,
            group_mode=mode,
            source_mode=source_mode,
            draft_signature=draft_signature,
            name=series_name,
            title=title,
            description=description,
            variants=variants,
            price=product_price,
            stock=product_stock,
            spec_names=unique_sku_names,
        )
        if duplicate_product_id:
            mark_activity_items_imported(
                batch_id,
                [item["id"] for item in series_items],
                duplicate_product_id,
                mode,
                draft_signature,
            )
            duplicated += 1
            continue
        product_id = create_product(
            name=series_name,
            price=product_price,
            stock=product_stock,
            description=description,
            image_paths=image_paths,
            manual_title=title,
            manual_description=description,
            ip_name=batch["ip_name"],
            event_name=batch["event_name"],
            name_variants=variants,
            product_type="多系列周边" if mode == "merged" else first["product_type"] or first["spec_name"],
            category="其他闲置",
            remark=(
                f"由活动批次 #{batch_id} 生成；上架方式："
                f"{'全部系列合并' if mode == 'merged' else '按系列拆分'}；"
                f"生成依据：{'完整 SKU 商品图' if source_mode == 'sku_reference' else '实物照片匹配'}；"
                "正式结果以发布后的闲鱼商品 ID/链接为准"
            ),
            cost_price=max(item["original_price"] for item in series_items),
            source_url="",
            publish_settings={
                "category": "其他闲置",
                "shipping_mode": "包邮",
                "service_options": ["描述不符包邮退"],
            },
            import_status="activity_draft",
        )
        save_spec_groups_from_text(product_id, spec_text)
        sku_by_name = {sku["sku_name"]: sku for sku in list_skus(product_id)}
        sku_item_groups: dict[str, list[dict]] = defaultdict(list)
        for item in series_items:
            sku_item_groups[sku_names[int(item["id"])]].append(item)
        for sku_name, sku_items in sku_item_groups.items():
            sku = sku_by_name.get(sku_name)
            if not sku:
                continue
            sku_image = next(
                (
                    image_path
                    for image_path in (
                        activity_item_product_image_path(item, images)
                        for item in sku_items
                    )
                    if image_path
                ),
                "",
            )
            evidence = "；".join(
                str(item.get("evidence") or "").strip()
                for item in sku_items
                if str(item.get("evidence") or "").strip()
            )
            update_sku(
                product_id,
                sku["id"],
                sku_name,
                min(item["suggested_price"] for item in sku_items),
                sum(item["stock"] for item in sku_items),
                sku_image,
                bool(sku["is_default"]),
                f"官方原价 ¥{max(item['original_price'] for item in sku_items):g}；{evidence}".strip("；"),
            )
        mark_activity_items_imported(
            batch_id,
            [item["id"] for item in series_items],
            product_id,
            mode,
            draft_signature,
        )
        created += 1
    source_note = "完整 SKU 商品图" if source_mode == "sku_reference" else "实物照片匹配"
    skipped_note = f"；另有 {skipped_by_photo_match} 条未匹配实物照片未生成" if skipped_by_photo_match else ""
    duplicate_note = f"；{duplicated} 个分组已存在相同内容，未重复生成" if duplicated else ""
    if mode == "merged":
        series_count = len({item["series_name"] for item in items})
        skipped_count = len(list_activity_items(batch_id)) - len(items)
        unapproved_note = f"；另有 {skipped_count} 条未确认或未匹配商品未生成" if skipped_count else ""
        if created == 0 and duplicated:
            return activity_redirect(
                batch_id,
                f"已存在相同内容的商品草稿，未重复生成；请在最终闲鱼输出里打开已有草稿继续发布{unapproved_note}",
            )
        return activity_redirect(
            batch_id,
            f"已按{source_note}将 {series_count} 个系列生成 {created} 个商品草稿{duplicate_note}{unapproved_note}，可进入商品页继续确认并发布",
        )
    if created == 0 and duplicated:
        return activity_redirect(
            batch_id,
            f"已存在相同内容的商品草稿，未重复生成；请在最终闲鱼输出里打开已有草稿继续发布{skipped_note}",
        )
    return activity_redirect(batch_id, f"已按{source_note}生成 {created} 个商品草稿{duplicate_note}{skipped_note}，可进入商品页继续确认并发布")

@app.get("/activity-offers/{share_token}", response_class=HTMLResponse, name="activity_offer")
def activity_offer(request: Request, share_token: str) -> HTMLResponse:
    batch = get_activity_batch_by_token(share_token)
    if not batch:
        raise HTTPException(status_code=404, detail="活动报价不存在")
    generated_products = latest_activity_generated_products(int(batch["id"]))
    images = {image["id"]: image for image in list_activity_images(batch["id"])}
    grouped: dict[str, list[dict]] = defaultdict(list)
    for item in list_activity_items(batch["id"], approved_only=True):
        item["source_images"] = [
            images[image_id]
            for image_id in item.get("source_image_ids") or []
            if image_id in images
        ]
        grouped[item["series_name"]].append(item)
    return templates.TemplateResponse(
        "activity_offer.html",
        {
            "request": request,
            "batch": batch,
            "generated_products": generated_products,
            "groups": grouped,
            "pricing_rule": activity_pricing_rule(batch),
        },
    )


@app.get("/accounts", response_class=HTMLResponse)
def accounts_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "accounts.html",
        {
            "request": request,
            "accounts": list_xianyu_accounts(),
            "message": request.query_params.get("message"),
        },
    )


@app.post("/accounts")
def create_account_action(
    name: str = Form(...),
    purpose: str = Form("both"),
    xianyu_user_id: str = Form(""),
) -> RedirectResponse:
    try:
        account_id = create_xianyu_account(name, purpose, xianyu_user_id)
    except ValueError as exc:
        return RedirectResponse(f"/accounts?{urlencode({'message': str(exc)})}", status_code=303)
    return RedirectResponse(
        f"/accounts?{urlencode({'message': f'账号 #{account_id} 已创建，请打开浏览器完成登录'})}",
        status_code=303,
    )


@app.post("/accounts/{account_id}/open-login")
def open_account_login(account_id: int) -> RedirectResponse:
    if not get_xianyu_account(account_id):
        raise HTTPException(status_code=404, detail="账号不存在")
    try:
        launch_account_browser(account_id)
    except Exception as exc:
        return RedirectResponse(
            f"/accounts?{urlencode({'message': f'打开登录浏览器失败：{str(exc) or repr(exc)}'})}",
            status_code=303,
        )
    return RedirectResponse(
        f"/accounts?{urlencode({'message': '账号浏览器已打开，请扫码登录；登录状态会自动更新'})}",
        status_code=303,
    )


@app.get("/collection-batches", response_class=HTMLResponse)
def collection_batches_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "collection_batches.html",
        {
            "request": request,
            "accounts": list_xianyu_accounts(),
            "batches": list_collection_batches(),
            "message": request.query_params.get("message"),
        },
    )


@app.post("/collection-batches")
def create_collection_batch_action(
    source_account_id: int = Form(...),
    detail_limit: int = Form(8),
) -> RedirectResponse:
    account = get_xianyu_account(source_account_id)
    if not account:
        raise HTTPException(status_code=404, detail="来源账号不存在")
    batch_id = create_collection_batch(source_account_id, detail_limit=detail_limit)
    try:
        launch_collection_worker(batch_id)
    except Exception as exc:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?{urlencode({'message': f'采集任务启动失败：{str(exc) or repr(exc)}'})}",
            status_code=303,
        )
    return RedirectResponse(
        f"/collection-batches/{batch_id}?{urlencode({'message': '采集任务已启动；首次使用该账号时请在浏览器完成登录'})}",
        status_code=303,
    )


@app.post("/collection-batches/{batch_id}/resume")
def resume_collection_batch_action(batch_id: int) -> RedirectResponse:
    if not get_collection_batch(batch_id):
        raise HTTPException(status_code=404, detail="采集批次不存在")
    try:
        launch_collection_worker(batch_id)
    except Exception as exc:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?{urlencode({'message': f'恢复失败：{str(exc) or repr(exc)}'})}",
            status_code=303,
        )
    return RedirectResponse(f"/collection-batches/{batch_id}?message=采集任务已恢复", status_code=303)


@app.post("/collection-batches/{batch_id}/refresh-trial-details")
def refresh_trial_details_action(
    batch_id: int,
    item_ids: list[int] = Form(default=[]),
) -> RedirectResponse:
    batch = get_collection_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="采集批次不存在")
    if item_ids:
        set_trial_items(batch_id, item_ids)
    reset_count = reset_trial_item_details(batch_id)
    if not reset_count:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?{urlencode({'message': '请先勾选需要采集详情的商品'})}",
            status_code=303,
        )
    update_collection_batch(batch_id, status="paused", error_message="")
    try:
        launch_collection_worker(batch_id)
    except Exception as exc:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?{urlencode({'message': f'重新采集启动失败：{str(exc) or repr(exc)}'})}",
            status_code=303,
        )
    return RedirectResponse(
        f"/collection-batches/{batch_id}?{urlencode({'message': f'正在重新采集 {reset_count} 条已勾选商品详情'})}",
        status_code=303,
    )


@app.get("/collection-batches/{batch_id}", response_class=HTMLResponse)
def collection_batch_detail(request: Request, batch_id: int) -> HTMLResponse:
    apply_manual_selection_policy(batch_id)
    batch = get_collection_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="采集批次不存在")
    items = list_collected_items(batch_id)
    return templates.TemplateResponse(
        "collection_batch_detail.html",
        {
            "request": request,
            "batch": batch,
            "items": items,
            "selectable_count": sum(item["status"] != "excluded_special" for item in items),
            "selected_count": sum(bool(item["is_trial"]) for item in items),
            "risk_warning_count": sum(bool(item.get("risk_flags")) for item in items),
            "message": request.query_params.get("message"),
        },
    )


@app.post("/collection-batches/{batch_id}/trial-selection")
def select_trial_items_action(
    batch_id: int,
    item_ids: list[int] = Form(default=[]),
) -> RedirectResponse:
    selected = set_trial_items(batch_id, item_ids, limit=8)
    return RedirectResponse(
        f"/collection-batches/{batch_id}?{urlencode({'message': f'已保存 {len(selected)} 条商品选择'})}",
        status_code=303,
    )


@app.post("/collection-batches/{batch_id}/import-trial")
def import_trial_items_action(
    batch_id: int,
    item_ids: list[int] = Form(default=[]),
) -> RedirectResponse:
    if item_ids:
        set_trial_items(batch_id, item_ids)
    selected_items = [item for item in list_collected_items(batch_id) if item["is_trial"]]
    items = [item for item in selected_items if item["status"] in {"eligible", "imported"}]
    blocked = len(selected_items) - len(items)
    created = 0
    reused = 0
    for item in items:
        _, was_created = import_collected_item(item["id"], trial=True)
        created += int(was_created)
        reused += int(not was_created)
    return RedirectResponse(
        f"/collection-batches/{batch_id}?{urlencode({'message': f'已选商品导入完成：新增 {created}，去重 {reused}，待补详情 {blocked}'})}",
        status_code=303,
    )


@app.post("/collection-batches/{batch_id}/complete-details")
def complete_collection_details_action(batch_id: int) -> RedirectResponse:
    batch = get_collection_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="采集批次不存在")
    allowed, reason = batch_trial_gate(batch_id)
    if not allowed:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?{urlencode({'message': reason})}",
            status_code=303,
        )
    update_collection_batch(batch_id, detail_limit=0, status="paused")
    try:
        launch_collection_worker(batch_id)
    except Exception as exc:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?{urlencode({'message': f'补全任务启动失败：{str(exc) or repr(exc)}'})}",
            status_code=303,
        )
    return RedirectResponse(
        f"/collection-batches/{batch_id}?message=正在补全剩余合格商品详情",
        status_code=303,
    )


@app.post("/collection-batches/{batch_id}/import-all")
def import_all_items_action(batch_id: int) -> RedirectResponse:
    batch = get_collection_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="采集批次不存在")
    if int(batch.get("detail_limit") or 0) > 0:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?message=请先在试发布通过后补全剩余商品详情",
            status_code=303,
        )
    allowed, reason = batch_trial_gate(batch_id)
    if not allowed:
        return RedirectResponse(
            f"/collection-batches/{batch_id}?{urlencode({'message': reason})}",
            status_code=303,
        )
    items = [item for item in list_collected_items(batch_id) if item["status"] in {"eligible", "imported"}]
    created = 0
    reused = 0
    for item in items:
        _, was_created = import_collected_item(item["id"], trial=False)
        created += int(was_created)
        reused += int(not was_created)
    return RedirectResponse(
        f"/collection-batches/{batch_id}?{urlencode({'message': f'全量导入完成：新增 {created}，去重 {reused}'})}",
        status_code=303,
    )


@app.get("/products/new", response_class=HTMLResponse)
def new_product(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "product_form.html",
        {"request": request, "product": None, "action": "/products", "message": request.query_params.get("message")},
    )


@app.get("/copy-templates", response_class=HTMLResponse)
def copy_templates_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "copy_templates.html",
        {
            "request": request,
            "templates": get_copy_templates(),
            "variables": TEMPLATE_VARIABLES,
            "message": request.query_params.get("message"),
        },
    )


@app.post("/copy-templates")
def save_copy_templates(
    xianyu_title: str = Form(""),
    description: str = Form(""),
    after_sale: str = Form(""),
    shipping_note: str = Form(""),
) -> RedirectResponse:
    update_copy_templates(
        {
            "xianyu_title": xianyu_title,
            "description": description,
            "after_sale": after_sale,
            "shipping_note": shipping_note,
        }
    )
    return RedirectResponse("/copy-templates?message=文案模板已保存", status_code=303)


@app.post("/products")
async def save_product(
    name: str = Form(...),
    xianyu_title: str = Form(""),
    manual_title: str = Form(""),
    manual_description: str = Form(""),
    ai_title: str = Form(""),
    ai_description: str = Form(""),
    copy_status: str = Form("manual"),
    ip_name: str = Form(""),
    character_name: str = Form(""),
    event_name: str = Form(""),
    name_variants: str = Form(""),
    product_type: str = Form(""),
    category: str = Form(""),
    remark: str = Form(""),
    cost_price: float = Form(0),
    price: float = Form(...),
    stock: int = Form(...),
    description: str = Form(""),
    after_sale: str = Form(""),
    shipping_note: str = Form(""),
    source_url: str = Form(""),
    images: list[UploadFile] = File(default=[]),
) -> RedirectResponse:
    image_paths = await save_uploads(images)
    create_product(
        name=name,
        price=price,
        stock=stock,
        description=description,
        image_paths=image_paths,
        xianyu_title=xianyu_title,
        manual_title=manual_title,
        manual_description=manual_description,
        ai_title=ai_title,
        ai_description=ai_description,
        copy_status="manual",
        ip_name=ip_name,
        character_name=character_name,
        event_name=event_name,
        name_variants=name_variants,
        product_type=product_type,
        category=category,
        remark=remark,
        cost_price=cost_price,
        after_sale=after_sale,
        shipping_note=shipping_note,
        source_url=source_url,
    )
    return redirect_with_message("商品已保存")


@app.get("/products/{product_id}/edit", response_class=HTMLResponse)
def edit_product(request: Request, product_id: int) -> HTMLResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    spec_groups = list_spec_groups(product_id)
    return templates.TemplateResponse(
        "product_form.html",
        {
            "request": request,
            "product": product,
            "skus": list_skus(product_id),
            "spec_groups": spec_groups,
            "spec_text": spec_groups_to_text(spec_groups),
            "action": f"/products/{product_id}",
            "message": request.query_params.get("message"),
        },
    )


@app.post("/products/{product_id}")
async def update_product_action(
    product_id: int,
    name: str = Form(...),
    xianyu_title: str = Form(""),
    manual_title: str = Form(""),
    manual_description: str = Form(""),
    ai_title: str = Form(""),
    ai_description: str = Form(""),
    copy_status: str = Form("manual"),
    ip_name: str = Form(""),
    character_name: str = Form(""),
    event_name: str = Form(""),
    name_variants: str = Form(""),
    product_type: str = Form(""),
    category: str = Form(""),
    remark: str = Form(""),
    cost_price: float = Form(0),
    price: float = Form(...),
    stock: int = Form(...),
    description: str = Form(""),
    after_sale: str = Form(""),
    shipping_note: str = Form(""),
    source_url: str = Form(""),
    existing_images: list[str] = Form(default=[]),
    images: list[UploadFile] = File(default=[]),
) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")

    image_paths = existing_images + await save_uploads(images)
    update_product(
        product_id=product_id,
        name=name,
        price=price,
        stock=stock,
        description=description,
        image_paths=image_paths,
        xianyu_title=xianyu_title,
        manual_title=manual_title,
        manual_description=manual_description,
        ai_title=ai_title,
        ai_description=ai_description,
        copy_status="manual",
        ip_name=ip_name,
        character_name=character_name,
        event_name=event_name,
        name_variants=name_variants,
        product_type=product_type,
        category=category,
        remark=remark,
        cost_price=cost_price,
        after_sale=after_sale,
        shipping_note=shipping_note,
        source_url=source_url,
    )
    return redirect_with_message("商品已更新")


@app.post("/products/{product_id}/skus")
async def create_sku_action(
    product_id: int,
    sku_name: str = Form(...),
    sku_price: float = Form(...),
    sku_stock: int = Form(...),
    sku_remark: str = Form(""),
    sku_is_default: str | None = Form(None),
    sku_image: UploadFile | None = File(default=None),
) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    image_path = await save_optional_upload(sku_image)
    create_sku(
        product_id=product_id,
        sku_name=sku_name,
        price=sku_price,
        stock=sku_stock,
        image_path=image_path,
        is_default=bool(sku_is_default),
        remark=sku_remark,
    )
    return RedirectResponse(f"/products/{product_id}/edit?message=SKU 已新增", status_code=303)


@app.post("/products/{product_id}/skus/{sku_id}")
async def update_sku_action(
    product_id: int,
    sku_id: int,
    sku_name: str = Form(...),
    sku_price: float = Form(...),
    sku_stock: int = Form(...),
    sku_remark: str = Form(""),
    sku_is_default: str | None = Form(None),
    existing_sku_image: str = Form(""),
    sku_image: UploadFile | None = File(default=None),
) -> RedirectResponse:
    product = get_product(product_id)
    sku = get_sku(product_id, sku_id)
    if not product or not sku:
        raise HTTPException(status_code=404, detail="SKU 不存在")
    image_path = await save_optional_upload(sku_image) or existing_sku_image
    update_sku(
        product_id=product_id,
        sku_id=sku_id,
        sku_name=sku_name,
        price=sku_price,
        stock=sku_stock,
        image_path=image_path,
        is_default=bool(sku_is_default),
        remark=sku_remark,
    )
    return RedirectResponse(f"/products/{product_id}/edit?message=SKU 已更新", status_code=303)


@app.post("/products/{product_id}/skus-bulk-update")
def bulk_update_skus_action(
    product_id: int,
    sku_ids: str = Form(""),
    sku_price: str = Form(""),
    sku_stock: str = Form(""),
) -> JSONResponse:
    if not get_product(product_id):
        raise HTTPException(status_code=404, detail="商品不存在")
    try:
        selected_ids = list(
            dict.fromkeys(int(value) for value in sku_ids.split(",") if value.strip())
        )
        price = float(sku_price) if sku_price.strip() else None
        stock = int(sku_stock) if sku_stock.strip() else None
    except ValueError:
        return JSONResponse({"ok": False, "message": "价格、库存或 SKU 选择无效"}, status_code=422)
    if not selected_ids:
        return JSONResponse({"ok": False, "message": "请先选择至少一个 SKU"}, status_code=422)
    if price is None and stock is None:
        return JSONResponse({"ok": False, "message": "请填写统一价格或统一库存"}, status_code=422)
    if (price is not None and price < 0) or (stock is not None and stock < 0):
        return JSONResponse({"ok": False, "message": "价格和库存不能小于 0"}, status_code=422)
    updated = bulk_update_skus(
        product_id,
        selected_ids,
        price=price,
        stock=stock,
    )
    return JSONResponse({"ok": True, "message": f"已批量保存 {updated} 个 SKU", "updated": updated})


@app.post("/products/{product_id}/skus/{sku_id}/delete")
def delete_sku_action(product_id: int, sku_id: int) -> RedirectResponse:
    product = get_product(product_id)
    sku = get_sku(product_id, sku_id)
    if not product or not sku:
        raise HTTPException(status_code=404, detail="SKU 不存在")
    delete_sku(product_id, sku_id)
    return RedirectResponse(f"/products/{product_id}/edit?message=SKU 已删除", status_code=303)


@app.post("/products/{product_id}/specs")
def save_product_specs(product_id: int, spec_text: str = Form("")) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    save_spec_groups_from_text(product_id, spec_text)
    return RedirectResponse(
        f"/products/{product_id}/edit?message=规格已保存，并已生成 SKU 组合",
        status_code=303,
    )


@app.post("/products/{product_id}/autosave")
async def autosave_product(product_id: int, request: Request) -> JSONResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    form = await request.form()
    uploaded_images = await save_uploads(
        [item for item in form.getlist("images") if getattr(item, "filename", None)]
    )
    persist_product_fields(product_id, product, form, uploaded_images=uploaded_images)
    return JSONResponse({"ok": True})


@app.post("/products/{product_id}/generate-ai-copy")
def generate_product_ai_copy(product_id: int) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    if not product.get("name_variants"):
        sku_names = [sku["sku_name"] for sku in list_skus(product_id)]
        if sku_names:
            product["name_variants"] = "\n".join(sku_names)
    draft = generate_xianyu_copy(product, get_copy_templates())
    update_ai_copy(product_id, draft["ai_title"], draft["ai_description"])
    return RedirectResponse(
        f"/products/{product_id}/edit?message=AI 文案草稿已生成",
        status_code=303,
    )


@app.post("/products/{product_id}/adopt-ai-copy")
def adopt_product_ai_copy(product_id: int) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    adopt_ai_copy(product_id)
    return RedirectResponse(
        f"/products/{product_id}/edit?message=已采用 AI 文案",
        status_code=303,
    )


@app.post("/products/{product_id}/clear-ai-copy")
def clear_product_ai_copy(product_id: int) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    clear_ai_copy(product_id)
    return RedirectResponse(
        f"/products/{product_id}/edit?message=AI 草稿已清空",
        status_code=303,
    )


@app.post("/products/{product_id}/delete")
def delete_product_action(product_id: int) -> RedirectResponse:
    delete_product(product_id)
    return redirect_with_message("商品已删除")


@app.post("/products/{product_id}/duplicate")
def duplicate_product_action(product_id: int) -> RedirectResponse:
    new_product_id = duplicate_product(product_id)
    if not new_product_id:
        raise HTTPException(status_code=404, detail="商品不存在")
    return redirect_with_message("已复制商品，副本已添加到商品列表")


@app.get("/products/{product_id}/publish-preview", response_class=HTMLResponse)
def publish_preview(request: Request, product_id: int) -> HTMLResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    skus = list_skus(product_id)
    spec_groups = list_spec_groups(product_id)
    draft = build_publish_draft(product, skus, spec_groups, BASE_DIR)
    target_accounts = [
        account
        for account in list_xianyu_accounts()
        if account.get("purpose") in {"target", "both"}
    ]
    return templates.TemplateResponse(
        "publish_preview.html",
        {
            "request": request,
            "product": product,
            "skus": skus,
            "spec_groups": spec_groups,
            "draft": draft,
            "is_multi_sku": draft["is_multi_sku"],
            "accounts": target_accounts,
            "publish_jobs": list_publish_jobs(product_id),
            "message": request.query_params.get("message"),
        },
    )


@app.post("/products/{product_id}/open-xianyu")
def open_xianyu_action(
    product_id: int,
    target_account_ids: list[int] = Form(default=[]),
) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    target_account_ids = list(dict.fromkeys(int(account_id) for account_id in target_account_ids))
    accounts = [get_xianyu_account(account_id) for account_id in target_account_ids]
    if not target_account_ids or any(account is None for account in accounts):
        return RedirectResponse(
            f"/products/{product_id}/publish-preview?{urlencode({'message': '请至少选择一个有效的发布账号'})}",
            status_code=303,
        )
    if product.get("source_snapshot_id"):
        source_item = get_collected_item(int(product["source_snapshot_id"]))
        if source_item and source_item.get("risk_flags"):
            message = "该商品包含引流风险标记，已禁止进入发布队列"
            return RedirectResponse(
                f"/products/{product_id}/publish-preview?{urlencode({'message': message})}",
                status_code=303,
            )
    skus = list_skus(product_id)
    spec_groups = list_spec_groups(product_id)
    draft = build_publish_draft(product, skus, spec_groups, BASE_DIR)
    if not draft["can_publish"]:
        message = "发布前校验未通过：" + "；".join(draft["errors"])
        return RedirectResponse(
            f"/products/{product_id}/publish-preview?{urlencode({'message': message})}",
            status_code=303,
        )
    results = []
    for account_id in target_account_ids:
        publish_job_id = create_publish_job(product_id, account_id)
        try:
            launch_status = launch_xianyu_worker(product_id, account_id, publish_job_id)
            results.append(
                f"账号 #{account_id}：{'已加入队列' if launch_status == 'queued' else '已启动'}（任务 #{publish_job_id}）"
            )
        except Exception as exc:
            error = str(exc) or repr(exc)
            update_publish_job(publish_job_id, "failed", error=error)
            results.append(f"账号 #{account_id}：启动失败（{error}）")
    message = "已为所选账号创建发布任务；最终发布仍需各账号人工确认。" + "；".join(results)
    return RedirectResponse(
        f"/products/{product_id}/publish-preview?{urlencode({'message': message})}",
        status_code=303,
    )


@app.post("/publish-jobs/{job_id}/mark-published")
def mark_publish_job_published(job_id: int) -> RedirectResponse:
    job = get_publish_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="发布任务不存在")
    if job["status"] not in {"needs_review", "published"}:
        return RedirectResponse(
            f"/products/{job['product_id']}/publish-preview?{urlencode({'message': '只有已通过回填校验的任务才能确认发布成功'})}",
            status_code=303,
        )
    update_publish_job(job_id, "published", verification=job.get("verification") or {})
    return RedirectResponse(
        f"/products/{job['product_id']}/publish-preview?{urlencode({'message': f'发布任务 #{job_id} 已确认成功'})}",
        status_code=303,
    )


@app.post("/import-text")
async def import_products_text(import_text: str = Form(...)) -> RedirectResponse:
    rows = parse_product_text(import_text)
    imported = 0
    for row in rows:
        if not row["name"]:
            continue
        image_paths = copy_import_images(row.get("image_paths", ""), UPLOAD_DIR)
        create_product(
            name=row["name"],
            price=row["price"],
            stock=row["stock"],
            description=row["description"],
            image_paths=image_paths,
            manual_title=row["name"],
            manual_description=row["description"],
            ip_name=row.get("ip_name", ""),
            character_name=row.get("character_name", ""),
            event_name=row.get("event_name", ""),
            cost_price=row.get("cost_price", 0),
            product_type=row.get("product_type", ""),
            category=row.get("category", ""),
            remark=row.get("remark", ""),
        )
        imported += 1

    return redirect_with_message(f"已识别并生成 {imported} 个商品")


@app.post("/import-activity-skus")
def import_activity_skus(
    product_name: str = Form(...),
    sku_price_text: str = Form(...),
    base_description: str = Form(""),
    default_stock: int = Form(1),
    ip_name: str = Form(""),
    event_name: str = Form(""),
    product_type: str = Form(""),
) -> RedirectResponse:
    rows = parse_sku_price_text(sku_price_text)
    if not rows:
        return redirect_with_message("没有识别到 SKU 价格清单，请确认每行是：商品名称 + 价格")

    first_price = rows[0]["price"]
    description = build_activity_sku_description(product_name, rows, base_description)
    product_id = create_product(
        name=product_name,
        price=first_price,
        stock=default_stock,
        description=description,
        image_paths=[],
        manual_title=product_name,
        manual_description=description,
        ip_name=ip_name,
        event_name=event_name,
        product_type=product_type or "商品类型",
        remark=f"活动 SKU 清单导入，共 {len(rows)} 个 SKU",
    )
    spec_name = format_spec_text_value(product_type or "商品类型")
    spec_text = f"{spec_name}: " + ", ".join(
        f"{format_spec_text_value(row['name'])}={row['price']:g}" for row in rows
    )
    save_spec_groups_from_text(product_id, spec_text)
    return RedirectResponse(
        f"/products/{product_id}/edit?message=已生成活动 SKU 商品草稿，共 {len(rows)} 个 SKU，请补充图片和描述",
        status_code=303,
    )


@app.post("/import-xianyu-link")
def import_xianyu_link(xianyu_url: str = Form(...)) -> RedirectResponse:
    try:
        draft = import_xianyu_source(xianyu_url, UPLOAD_DIR)
    except XianyuSourceError as exc:
        return redirect_with_message(f"读取闲鱼链接失败：{exc}")
    except Exception as exc:
        return redirect_with_message(f"读取闲鱼链接失败：{str(exc) or repr(exc)}")

    title = draft["title"]
    description = draft["description"]
    if draft["source_url"] and draft["source_url"] not in description:
        description = f"{description}\n\n来源链接：{draft['source_url']}".strip()

    product_id = create_product(
        name=title,
        price=draft["price"],
        stock=draft["stock"],
        description=description,
        image_paths=draft["image_paths"],
        manual_title=title,
        manual_description=description,
        source_url=draft["source_url"],
        remark=f"来源链接：{draft['source_url']}",
    )
    return RedirectResponse(
        f"/products/{product_id}/edit?message=已从闲鱼链接生成商品草稿，请检查标题、描述、图片和规格",
        status_code=303,
    )


@app.post("/api/generate-copy")
async def generate_copy_action(
    name: str = Form(...),
    ip_name: str = Form(""),
    character_name: str = Form(""),
    event_name: str = Form(""),
    name_variants: str = Form(""),
    product_type: str = Form(""),
    category: str = Form(""),
    remark: str = Form(""),
    cost_price: float = Form(0),
    stock: int = Form(1),
) -> JSONResponse:
    copy = generate_copy(
        CopyInput(
            name=name,
            ip_name=ip_name,
            character_name=character_name,
            event_name=event_name,
            name_variants=name_variants,
            product_type=product_type,
            category=category,
            remark=remark,
            cost_price=cost_price,
            stock=stock,
        ),
        get_copy_templates(),
    )
    return JSONResponse(copy)


def build_activity_sku_description(product_name: str, rows: list[dict], base_description: str) -> str:
    lines = [product_name.strip()]
    if base_description.strip():
        lines.append(base_description.strip())
    lines.append("可选商品类型：")
    for row in rows:
        lines.append(f"- {row['name']}：¥{row['price']:g}")
    return "\n".join(lines).strip()


def activity_pricing_rule(batch: dict) -> PricingRule:
    return PricingRule(
        markup_rate=float(batch.get("markup_rate") or 0),
        fixed_fee=float(batch.get("fixed_fee") or 0),
        shipping_fee=float(batch.get("shipping_fee") or 0),
        round_to=float(batch.get("round_to") or 1),
    )


def save_activity_extracted_items(batch: dict, extracted: list[dict]) -> None:
    rule = activity_pricing_rule(batch)
    name_counts: dict[str, int] = defaultdict(int)
    for item in extracted:
        name = re.sub(r"\s+", " ", str(item.get("item_name") or "")).strip()
        name_counts[name.casefold()] += 1
    for item in extracted:
        if batch.get("group_mode") == "by_category" and (
            not str(item.get("group_name") or "").strip()
            or str(item.get("group_name") or "").strip() == "全部商品"
        ):
            item["group_name"] = str(
                item.get("product_type") or item.get("series_name") or "其他商品"
            ).strip()
        else:
            item["group_name"] = str(item.get("group_name") or "全部商品").strip() or "全部商品"
        item["suggested_price"] = suggest_price(
            item["original_price"],
            rule,
            item.get("component_count", 1),
        )
        item_name = re.sub(r"\s+", " ", str(item.get("item_name") or "")).strip()
        naming_issues = []
        if len(item_name) > 12:
            naming_issues.append("SKU 名称超过 12 个字符")
        if name_counts[item_name.casefold()] > 1:
            naming_issues.append("SKU 名称重复")
        if naming_issues:
            item["needs_review"] = True
            note = "、".join(naming_issues) + "，请人工修改"
            evidence = str(item.get("evidence") or "").strip()
            if note not in evidence:
                item["evidence"] = "；".join(filter(None, [evidence, note]))
        item["approved"] = False
    replace_activity_items(int(batch["id"]), extracted)
    update_activity_batch(
        int(batch["id"]),
        name=batch["name"],
        event_name=batch["event_name"],
        ip_name=batch["ip_name"],
        notes=batch["notes"],
        markup_rate=batch["markup_rate"],
        fixed_fee=batch["fixed_fee"],
        shipping_fee=batch["shipping_fee"],
        round_to=batch["round_to"],
        status="review",
        analysis_error="",
    )


def build_activity_listing_title(batch: dict, series_name: str, items: list[dict]) -> str:
    product_types = list(
        dict.fromkeys(
            str(item.get("product_type") or "").strip()
            for item in items
            if str(item.get("product_type") or "").strip()
        )
    )
    content_parts = [
        str(batch.get("ip_name") or "").strip(),
        str(batch.get("event_name") or "").strip(),
        str(series_name or "").strip(),
        " ".join(product_types),
    ]
    unique_parts: list[str] = []
    for part in content_parts:
        normalized = re.sub(r"\s+", " ", part).strip()
        if normalized and normalized.casefold() not in {
            existing.casefold() for existing in unique_parts
        }:
            unique_parts.append(normalized)

    # Activity names often already contain the IP, while a series name may
    # contain both the activity and product type. Keep only the most descriptive
    # text instead of rendering the same words two or three times.
    compact_parts = [
        part
        for index, part in enumerate(unique_parts)
        if not any(
            index != other_index
            and part.casefold() in other.casefold()
            and len(part) < len(other)
            for other_index, other in enumerate(unique_parts)
        )
    ]
    title = f"【现货包邮】{' '.join(compact_parts)}"
    return title[:60].rstrip()


def build_activity_publish_description(batch: dict, title: str) -> str:
    lines = [
        title,
        "偏远地区补邮+3",
        "官方正品，盲抽仅拆确认角色带原袋",
        "默认官瑕别针伤，不接受到手刀",
        "库存可直拍，售出不退换",
    ]
    if batch.get("notes"):
        lines.extend(["", str(batch["notes"]).strip()])
    return "\n".join(lines).strip()


def activity_item_text(item: dict) -> str:
    return " ".join(
        str(item.get(field) or "")
        for field in (
            "series_name",
            "item_name",
            "character_name",
            "product_type",
            "spec_name",
            "evidence",
        )
    )


def is_activity_bonus_item(item: dict) -> bool:
    text = activity_item_text(item)
    return any(keyword in text for keyword in ("满赠", "赠品", "特典", "购满", "满送"))


def activity_blind_listing_kind(item: dict) -> str:
    text = activity_item_text(item)
    if any(keyword in text for keyword in ("端盒", "整盒", "一盒", "盒装")):
        return "端盒"
    if any(keyword in text for keyword in ("盲盒", "盲抽", "一抽", "随机", "抽赏")):
        return "盲抽"
    return ""


def activity_special_listing_group(batch: dict, item: dict) -> str:
    blind_kind = activity_blind_listing_kind(item)
    if blind_kind:
        return f"{batch['name']} {blind_kind}"
    if is_activity_bonus_item(item):
        series_name = str(item.get("series_name") or batch["name"]).strip()
        return f"{series_name} 满赠"
    return ""


def activity_item_product_image_path(item: dict, images: dict[int, dict]) -> str:
    for image_id in item.get("sku_image_ids") or []:
        image = images.get(int(image_id))
        if image and image.get("image_kind") == "sku":
            return str(image.get("image_path") or "")
    for image_id in item.get("source_image_ids") or []:
        image = images.get(int(image_id))
        if image and image.get("image_kind") in {"product", "sku"}:
            return str(image.get("image_path") or "")
    return ""


def activity_item_has_product_image(item: dict, images: dict[int, dict]) -> bool:
    return bool(activity_item_product_image_path(item, images))


def activity_listing_image_ids(
    source_mode: str,
    group_mode: str,
    items: list[dict],
    images: dict[int, dict],
) -> set[int]:
    all_product_ids = {
        int(image_id)
        for image_id, image in images.items()
        if image.get("image_kind") in {"product", "gallery"}
    }
    if source_mode == "sku_reference" or group_mode == "merged":
        return all_product_ids
    selected_ids = {
        int(image_id)
        for item in items
        for image_id in (item.get("source_image_ids") or [])
        if images.get(int(image_id), {}).get("image_kind") in {"product", "gallery"}
    }
    if selected_ids:
        return selected_ids
    if any(is_activity_bonus_item(item) or activity_blind_listing_kind(item) for item in items):
        return all_product_ids
    return selected_ids


def build_activity_listing_sku_names(items: list[dict]) -> dict[int, str]:
    names: dict[int, str] = {}
    for item in items:
        item_id = int(item["id"])
        item_name = re.sub(r"\s+", " ", str(item.get("item_name") or "")).strip()
        blind_kind = activity_blind_listing_kind(item)
        if blind_kind:
            base_name = re.sub(
                r"(?:盲盒|盲抽|端盒|整盒|一盒|盒装|一抽|随机|抽赏)$",
                "",
                item_name,
            ).strip()
            if not base_name:
                base_name = re.sub(
                    r"\s+",
                    " ",
                    str(item.get("product_type") or item.get("series_name") or "商品"),
                ).strip()
            names[item_id] = f"{base_name}{blind_kind}"
        else:
            names[item_id] = item_name
    return names


def activity_sku_price_for_name(
    items: list[dict],
    sku_names: dict[int, str],
    sku_name: str,
) -> float:
    prices = [
        float(item["suggested_price"])
        for item in items
        if sku_names[int(item["id"])] == sku_name
    ]
    return min(prices) if prices else 0.0


def find_duplicate_activity_product(
    *,
    batch_id: int,
    group_mode: str,
    source_mode: str,
    draft_signature: str,
    name: str,
    title: str,
    description: str,
    variants: str,
    price: float,
    stock: int,
    spec_names: list[str],
) -> int | None:
    matched_product_id = find_activity_generated_product_by_signature(
        batch_id,
        draft_signature,
    )
    if matched_product_id:
        return matched_product_id
    expected_signature = activity_product_signature(
        group_mode=group_mode,
        source_mode=source_mode,
        name=name,
        title=title,
        description=description,
        variants=variants,
        price=price,
        stock=stock,
        spec_names=spec_names,
    )
    for product_id in list_activity_generated_product_ids(batch_id):
        product = get_product(product_id)
        if not product:
            continue
        skus = list_skus(product_id)
        candidate_signature = activity_product_signature(
            group_mode=group_mode,
            source_mode=source_mode,
            name=str(product.get("name") or ""),
            title=str(product.get("manual_title") or product.get("xianyu_title") or ""),
            description=str(product.get("manual_description") or product.get("description") or ""),
            variants=str(product.get("name_variants") or ""),
            price=float(product.get("price") or 0),
            stock=int(product.get("stock") or 0),
            spec_names=[str(sku.get("sku_name") or "") for sku in skus],
        )
        if candidate_signature == expected_signature:
            return int(product_id)
    return None


def activity_product_signature(
    *,
    group_mode: str,
    source_mode: str,
    name: str,
    title: str,
    description: str,
    variants: str,
    price: float,
    stock: int,
    spec_names: list[str],
) -> tuple:
    return (
        normalize_signature_text(group_mode),
        normalize_signature_text(source_mode),
        normalize_signature_text(name),
        normalize_signature_text(title),
        normalize_signature_text(description),
        normalize_signature_text(variants),
        round(float(price or 0), 2),
        int(stock or 0),
        tuple(normalize_signature_text(name) for name in spec_names),
    )


def activity_product_signature_text(**kwargs: object) -> str:
    return repr(activity_product_signature(**kwargs))


def normalize_signature_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def activity_sku_name_issues(
    items: list[dict],
    max_length: int = 12,
    sku_names: dict[int, str] | None = None,
) -> dict[int, str]:
    normalized_names: dict[int, str] = {}
    counts: dict[str, int] = defaultdict(int)
    for item in items:
        item_id = int(item["id"])
        name = (
            sku_names[item_id]
            if sku_names and item_id in sku_names
            else re.sub(r"\s+", " ", str(item.get("item_name") or "")).strip()
        )
        normalized_names[item_id] = name
        counts[name.casefold()] += 1
    issues: dict[int, str] = {}
    for item_id, name in normalized_names.items():
        reasons = []
        if not name:
            reasons.append("规格名称为空")
        elif len(name) > max_length:
            reasons.append(f"“{name}”超过 {max_length} 个字符")
        if name and counts[name.casefold()] > 1 and name not in {"盲抽", "端盒"}:
            reasons.append(f"“{name}”重复")
        if reasons:
            issues[item_id] = "，".join(reasons)
    return issues


def build_activity_sku_names(items: list[dict], max_length: int = 12) -> dict[int, str]:
    issues = activity_sku_name_issues(items, max_length)
    if issues:
        raise ValueError("；".join(issues.values()))
    return {
        int(item["id"]): re.sub(
            r"\s+", " ", str(item.get("item_name") or "")
        ).strip()
        for item in items
    }


def activity_redirect(
    batch_id: int,
    message: str,
    fragment: str = "",
) -> RedirectResponse:
    suffix = f"#{fragment}" if fragment else ""
    return RedirectResponse(
        f"/activities/{batch_id}?{urlencode({'message': message})}{suffix}",
        status_code=303,
    )


def format_spec_text_value(value: str) -> str:
    return str(value).replace(",", "，").replace("\n", " ").strip()


def redirect_with_message(message: str) -> RedirectResponse:
    return RedirectResponse(f"/?{urlencode({'message': message})}", status_code=303)


def persist_product_fields(
    product_id: int,
    product: dict,
    form: object,
    uploaded_images: list[str] | None = None,
) -> None:
    def text(name: str, default: str = "") -> str:
        value = form.get(name) if hasattr(form, "get") else None
        if value is None:
            return str(product.get(name, default) or default)
        return str(value)

    def number(name: str, default: float) -> float:
        raw = text(name, str(default)).strip()
        try:
            return float(raw)
        except ValueError:
            return float(default or 0)

    def integer(name: str, default: int) -> int:
        raw = text(name, str(default)).strip()
        try:
            return int(float(raw))
        except ValueError:
            return int(default or 0)

    image_paths = product.get("image_paths") or []
    if hasattr(form, "getlist"):
        submitted_images = [str(item) for item in form.getlist("existing_images") if str(item)]
        if submitted_images or form.get("existing_images_touched") is not None:
            image_paths = submitted_images
    if uploaded_images:
        image_paths = image_paths + uploaded_images

    name = text("name", product.get("name", "")).strip()
    if not name:
        return

    update_product(
        product_id=product_id,
        name=name,
        price=number("price", product.get("price", 0)),
        stock=integer("stock", product.get("stock", 0)),
        description=text("description", product.get("description", "")),
        image_paths=image_paths,
        xianyu_title=text("xianyu_title", product.get("xianyu_title", "")),
        manual_title=text("manual_title", product.get("manual_title", "")),
        manual_description=text("manual_description", product.get("manual_description", "")),
        ai_title=text("ai_title", product.get("ai_title", "")),
        ai_description=text("ai_description", product.get("ai_description", "")),
        copy_status=text("copy_status", product.get("copy_status", "manual")),
        ip_name=text("ip_name", product.get("ip_name", "")),
        character_name=text("character_name", product.get("character_name", "")),
        event_name=text("event_name", product.get("event_name", "")),
        name_variants=text("name_variants", product.get("name_variants", "")),
        product_type=text("product_type", product.get("product_type", "")),
        category=text("category", product.get("category", "")),
        remark=text("remark", product.get("remark", "")),
        cost_price=number("cost_price", product.get("cost_price", 0)),
        after_sale=text("after_sale", product.get("after_sale", "")),
        shipping_note=text("shipping_note", product.get("shipping_note", "")),
        source_url=text("source_url", product.get("source_url", "")),
    )


async def save_uploads(files: list[UploadFile]) -> list[str]:
    image_paths: list[str] = []
    for upload in files:
        if not upload.filename:
            continue
        if upload.content_type and not upload.content_type.startswith("image/"):
            continue
        filename = unique_upload_name(upload.filename)
        target = UPLOAD_DIR / filename
        target.write_bytes(await upload.read())
        image_paths.append(f"/uploads/{filename}")
    return image_paths


async def save_optional_upload(upload: UploadFile | None) -> str:
    if not upload or not upload.filename:
        return ""
    if upload.content_type and not upload.content_type.startswith("image/"):
        return ""
    filename = unique_upload_name(upload.filename)
    target = UPLOAD_DIR / filename
    target.write_bytes(await upload.read())
    return f"/uploads/{filename}"


def unique_upload_name(filename: str) -> str:
    safe = safe_filename(filename)
    stem = Path(safe).stem
    suffix = Path(safe).suffix
    target = UPLOAD_DIR / safe
    counter = 1
    while target.exists():
        safe = f"{stem}_{counter}{suffix}"
        target = UPLOAD_DIR / safe
        counter += 1
    return safe


def safe_filename(filename: str) -> str:
    name = Path(filename).name
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name or "upload.bin"
