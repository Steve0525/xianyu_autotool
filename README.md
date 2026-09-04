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

## 活动图片自动建品

顶部导航进入“活动建品”，可以按以下流程创建一批活动商品：

1. 新建活动批次。默认把完整 SKU 池合并生成一个商品链接，并按“每件独立商品在官方原价上加 10 元”初步报价；需要时可以切换为按目标分组拆成多个链接。
2. 分别上传三类图片：最终发布到闲鱼的商品图、活动海报/价目表等识别资料图，以及绑定到具体规格的单个 SKU 实拍图。三类图片互不混用；最终商品图可先上传超过 9 张，再在发布前删选到 9 张以内。
3. 默认使用“ChatGPT 订阅识图”：下载识图包，把图片和预制提示词发给 ChatGPT，再把返回的 JSON 粘贴回工具。超过 20 张时，识图包会自动拆成每批最多 20 张；必须在同一个 ChatGPT 对话中按编号发送，最后一批会生成完整 JSON。该流程不调用 API。
4. 如已配置独立计费的 `OPENAI_API_KEY`，可以使用“API 自动识别”一键完成识图和草稿导入。图片超过 20 张时后端会自动分批，无需复制粘贴。
5. 工具先形成不遗漏、不重复的总 SKU 池，再根据 JSON 中的 `groups` 展示目标链接分组；人工可批量确认，也可修改单条 SKU 的名称、价格、库存、分组和规格图片。
6. 默认将全部已确认 SKU 合并为一个商品，也可以按目标分组拆分。发布图只使用“最终商品图”，不会自动生成总览图，也不会把资料图或 SKU 图混入闲鱼图册；SKU 图只绑定到对应规格。
7. 进入原有“发布前确认”流程，网页自动发布分类固定使用“其他闲置”。
8. 发布成功并取得闲鱼商品 ID / 链接才算最终输出。本地活动报价页只用于内部核对，不是最终链接。

AI 识图需要配置：

```powershell
$env:OPENAI_API_KEY="..."
```

默认使用 `gpt-5.6`，也可以通过环境变量覆盖：

```powershell
$env:OPENAI_ACTIVITY_MODEL="gpt-5.6"
```

没有配置 API Key 时，仍可在活动详情页手工新增商品草稿。识图得到的库存默认需要人工核对，
不会仅凭一张实拍图猜测实际数量。
