# 商品图识别裁切工具

这个目录是一个独立的小工具项目，第一阶段解决：

- 输入一张商品总图或详情图
- 自动识别图里的多个商品区域
- 按区域裁切成多张独立商品图
- 输出到指定目录，并生成一份 `manifest.json`

后续可以继续接：

- 从飞书表格读取商品系列、SKU、参考图
- 根据图片相似度找到同系列商品
- 从参考图里裁切指定商品块
- 贴回到最终商品图片模板或原文件里

## 安装依赖

```powershell
pip install -r product_image_tool/requirements.txt
```

## 基础用法

单张图片：

```powershell
python -m product_image_tool.cli crop --input "D:\images\source.jpg" --output "D:\images\crops"
```

批量处理目录：

```powershell
python -m product_image_tool.cli crop --input "D:\images\raw" --output "D:\images\crops"
```

如果默认切得太碎或漏切，可以调参数：

```powershell
python -m product_image_tool.cli crop --input "D:\images\source.jpg" --output "D:\images\crops" --min-area-ratio 0.01 --padding 24
```

## GPT 视觉定位裁切

对海报、长图、复杂商品图，推荐使用 GPT 视觉定位。它会根据商品名理解目标商品，再返回原图坐标，本地按坐标裁切。

先配置 OpenAI API Key：

```powershell
$env:OPENAI_API_KEY="你的 key"
```

把飞书商品名放进 UTF-8 文本文件，避免 PowerShell 中文转码问题：

```text
鹿目圆 - 2026 SEE YOU at PIZZA × 魔法少女小圆 圆梦如织 - Girl's Party限定立牌
```

只定位，不裁图：

```powershell
python -m product_image_tool.cli gpt-locate --input "D:\images\poster.jpg" --product-name-file "D:\images\product_name.txt"
```

定位并裁图：

```powershell
python -m product_image_tool.cli gpt-crop --input "D:\images\poster.jpg" --output "D:\images\crops" --product-name-file "D:\images\product_name.txt"
```

输出包括：

- 裁切图：`原图名__gpt__商品名.png`
- 调试图：`原图名__gpt__商品名__debug.png`
- 坐标和置信度：`manifest.json`

如果模型不确定，默认 `confidence < 0.70` 会拒绝自动裁图，可以通过 `--min-confidence` 调整。

## 输出

每张裁切图会输出成：

```text
原图名__crop_001.png
原图名__crop_002.png
```

同时输出：

```text
manifest.json
```

里面记录每个裁切块来自哪张原图、坐标、尺寸、输出文件路径。

## 后续扩展入口

- `cropper.py`：商品区域识别与裁切
- `gpt_locator.py`：GPT 视觉定位与裁切
- `matcher.py`：图片相似度匹配预留
- `compositor.py`：把裁切图贴回模板图预留
- `feishu_catalog.py`：飞书商品图片目录读取预留
