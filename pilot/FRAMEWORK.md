# framework 本地核验

2026-12-27 09:31 +08:00，工程牵头。当前项目满足模型分工和四模块交接目标，旧库首次巡检有一项兼容性限制。

- **分工与组织**　[模型准则](../managers/MODELS.md)（SHA-256 前缀 `daf201c59485`）与[路由](../managers/ROUTING.md)、三位经理职责及 `routing` 第 1 版一致。依赖决定先后，执行者默认继承模型，换型须授权，经理复核、PA 验收。模型配置沿用 PA 核对记录，未做性能测试。CLI 角色由调用方声明。
- **项目与验收**　`projects framework` 和任务历史显示，PA 于 09:30:14 验收研究里程碑 `policy` 的 `model-policy`，工程于 09:30:43 启动 `verification` 的 `framework-audit`。临时库中，上游待审时下游启动受阻，验收后可启动。工程尝试验收上游、自验和签结均返回 `requires --role personal`，自验失败后状态和历史不变。
- **记忆**　工程独立运行 `recall --project framework`，读到 PA 的全局偏好、项目决策和排程记录，以及研究写入的 `model-guide` 第 1 版，来源指向模型准则。省略项目时只读到全局偏好。
- **监督**　`python3 -m unittest discover -s tests -v` 复跑通过 18/18，含阻塞提醒、只读巡检、上游重开后的下游返工、改期限制及最终交付依赖完整性。提交前 `python3 board.py --role engineering watch` 返回 `[]`，临时库能检出待审项。

**旧库限制**　临时库仅用 `board.SCHEMA` 建旧表并放入一张未完成卡，首次直接执行 `watch` 退出码为 1，报 `no such table: milestones`。先执行 `list` 迁移后巡检正常。当前项目库已迁移，建议 PA 在升级说明中注明首次巡检前的迁移步骤。

**PA 复核补充**　已将直接巡检旧库的报错改为明确要求先运行 `list`，并测试旧库在巡检时保持只读、迁移后可正常巡检。已复跑 18 个测试。定时任务已核对配置与下一次运行时间，尚未观察到首次自动触发。
