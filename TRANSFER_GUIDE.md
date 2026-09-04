# 闲鱼下架商品恢复与多账号发布

## 使用顺序

1. 启动应用并打开 `http://127.0.0.1:8000/accounts`。
2. 分别创建来源账号 A 和目标发布账号 B；每个账号点击“打开登录浏览器”并扫码登录。
3. 打开 `/collection-batches`，选择账号 A，并使用默认的“先试采 8 条”创建批次。系统会扫描完整下架列表，但第一轮只下载和解析 8 条完整商品。
4. 在批次详情页等待状态变为 `completed`，检查无库存、专拍、引流风险、缺字段和失败统计。
5. 保留系统默认选择的 8 条试验商品，或人工改选 5–10 条，然后导入试验商品。
6. 从商品列表进入“发布前确认”，选择账号 B。系统只负责预填和校验，最终“发布”按钮由人工点击。
7. 所有试验商品均记录为 `published` 后，回到批次详情页点击“试发布通过，补全剩余详情”。补全完成后再执行全量导入。

## 安全边界

- 来源账号页面只读，不执行编辑、删除或重新上架。
- 库存为空、`-`、0，以及标题含 `【专拍】` 的商品不会进入恢复队列。
- 引流内容保留原始快照，但状态为 `risk_quarantined`，不能导入或发布。
- 浏览器登录信息保存在 `browser-profiles/account-<id>/`，账号之间不共享。
- 原图保存在 `uploads/recovered/batch-<id>/`。
- 采集日志位于 `logs/xianyu_collection_<batch-id>.log`，发布日志位于 `logs/xianyu_worker.log`。

## 状态说明

- 批次：`pending`、`running`、`needs_login`、`paused`、`completed`、`failed`
- 采集项：`eligible`、`excluded_no_stock`、`excluded_special`、`risk_quarantined`、`incomplete`、`imported`、`failed`
- 发布任务：`queued`、`filling`、`needs_review`、`published`、`failed`

如果登录过期或页面出现验证码，任务会停止并等待人工登录，不会尝试绕过。
