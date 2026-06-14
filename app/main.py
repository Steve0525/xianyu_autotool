from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .ai_copy import CopyInput, TEMPLATE_VARIABLES, generate_copy
from .database import (
    adopt_ai_copy,
    clear_ai_copy,
    create_sku,
    create_product,
    delete_product,
    delete_sku,
    duplicate_product,
    get_copy_templates,
    get_product,
    get_sku,
    init_db,
    list_spec_groups,
    list_products,
    list_skus,
    save_spec_groups_from_text,
    spec_groups_to_text,
    update_ai_copy,
    update_copy_templates,
    update_product,
    update_sku,
)
from .importers import copy_import_images, parse_product_text
from .services.copywriter import generate_xianyu_copy
from .services.xianyu_source import XianyuSourceError, import_xianyu_source
from .xianyu_launcher import LOG_PATH, launch_xianyu_worker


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


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        "product_list.html",
        {"request": request, "products": list_products(), "message": request.query_params.get("message")},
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
    return templates.TemplateResponse(
        "publish_preview.html",
        {
            "request": request,
            "product": product,
            "skus": skus,
            "spec_groups": spec_groups,
            "is_multi_sku": len(skus) > 1,
            "message": request.query_params.get("message"),
        },
    )


@app.post("/products/{product_id}/open-xianyu")
def open_xianyu_action(product_id: int) -> RedirectResponse:
    product = get_product(product_id)
    if not product:
        raise HTTPException(status_code=404, detail="商品不存在")
    try:
        launch_xianyu_worker(product_id)
    except Exception as exc:
        error = str(exc) or repr(exc)
        return redirect_with_message(f"启动闲鱼浏览器失败：{error}")
    return redirect_with_message(f"正在打开闲鱼浏览器，请稍等。失败详情会写入：{LOG_PATH}")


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
        if submitted_images:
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
