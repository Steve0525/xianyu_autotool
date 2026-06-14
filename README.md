# 闲鱼商品上架工具 MVP

本项目是一个本地运行的闲鱼商品上架辅助工具 MVP。

已包含：

- FastAPI + Jinja2 页面
- SQLite 本地数据库
- 商品新增、编辑、删除、列表
- 商品图片上传
- 粘贴文本批量导入商品
- 本地 AI 文案模块：根据商品名称、IP、角色、活动名称、成本单价、库存生成闲鱼标题、商品描述、售后说明、发货说明
- Playwright 打开闲鱼网页并自动填写标题、价格、描述、图片
- 不点击发布按钮

## 启动方式

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
uvicorn app.main:app --reload
```

如果你的终端提示找不到 `python`，可以先用本机 Python 的完整路径创建虚拟环境，例如：

```powershell
& "C:\Users\93171\AppData\Local\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m uvicorn app.main:app --reload
```

打开：

```text
http://127.0.0.1:8000
```

## 文本导入格式

商品列表页提供一个大文本框，把商品信息复制粘贴进去后点击“识别并生成商品”。

### 格式一：表格粘贴

支持逗号分隔或从 Excel 直接复制的 Tab 分隔文本。

```text
name,price,stock,description,image_paths
复古台灯,39.9,2,暖光可调,D:\images\a.jpg;D:\images\b.jpg
折叠椅,58,1,九成新，仅自提,D:\images\chair.jpg
```

也兼容中文表头：

```text
商品名称,价格,库存,描述,图片
复古台灯,39.9,2,暖光可调,D:\images\a.jpg
```

### 格式二：分段粘贴

每个商品之间空一行：

```text
商品名称：复古台灯
价格：39.9
库存：2
描述：暖光可调，适合床头
图片：D:\images\a.jpg;D:\images\b.jpg

商品名称：折叠椅
价格：58
库存：1
描述：九成新，仅自提
图片：D:\images\chair.jpg
```

`图片` / `image_paths` 可以填写本机已有图片路径，多个图片用英文分号分隔。导入时会把这些图片复制到项目的 `uploads/` 目录。

## AI 文案模块

在新增/编辑商品页填写：

```text
商品名称、IP、角色、活动名称、成本单价、库存
```

点击“生成文案”，会自动生成：

```text
闲鱼标题
商品描述
售后说明
发货说明
```

当前版本是本地规则生成，不依赖外部大模型 API。文案风格偏二次元代购闲鱼话术，包含现货直拍、预售说明、官瑕默认不退、默认包邮、可自选角色等内容。

## 文案模板

顶部导航进入：

```text
文案模板
```

可以编辑固定话术模板。生成文案时会自动替换变量，例如：

```text
{name}
{ip_name}
{character_name}
{event_name}
{cost_price}
{stock}
{sale_mode}
```

保存模板后，新增/编辑商品页点击“生成文案”会直接使用最新模板。

编辑商品页的“套用文案模板”会把模板结果直接填入正式标题和正式描述；“生成 AI 文案”会把模板结果写入 AI 草稿，点击“采用 AI 文案”后才覆盖正式文案。

同一 IP / 活动下有多个角色或多个商品名时，可以在“多个商品名称/角色”里每行填写一个。模板中可使用：

```text
{name_variants}
{name_list}
```

如果没有填写“多个商品名称/角色”，但商品已经维护了多个 SKU，生成 AI 草稿时会自动使用 SKU 名称作为名称列表。

## SKU 规格

商品编辑页支持维护多个 SKU：

```text
SKU 名称、价格、库存、SKU 图片、默认 SKU、备注
```

一个商品没有 SKU 时，发布确认页会按商品基础价格和库存展示；一个 SKU 视为单规格商品；多个 SKU 视为多规格商品。

点击商品列表的“发布前确认”会先展示正式文案和所有 SKU，勾选确认后才会打开闲鱼填写页面。

## Playwright 说明

点击商品列表里的“打开闲鱼填写”后，系统会启动一个可视化 Chromium 浏览器。

首次使用需要扫码或登录闲鱼。登录态会保存在：

```text
browser-profile/
```

默认打开地址：

```text
https://www.goofish.com/
```

如果你的闲鱼发布页地址不同，可以设置环境变量：

```powershell
$env:XIANYU_PUBLISH_URL="https://www.goofish.com/"
```

由于闲鱼网页端 DOM 可能变化，自动填写逻辑采用多组候选选择器和文本匹配。如果页面结构更新，主要调整：

```text
app/xianyu_automation.py
```

## OpenAI Computer Use check

Current OpenAI Computer Use support is checked through the Responses API with:

```text
model: gpt-5.5
tool: computer
```

This project still uses Playwright for the Xianyu browser automation flow. The
OpenAI Computer Use dependency is optional and can be checked with:

```powershell
python scripts/check_openai_computer_use.py
```

To make a real API call and verify account/model access:

```powershell
$env:OPENAI_API_KEY="..."
$env:OPENAI_COMPUTER_USE_LIVE_CHECK="1"
python scripts/check_openai_computer_use.py
```

Without `OPENAI_COMPUTER_USE_LIVE_CHECK=1`, the script only verifies local
configuration and does not call the API.
