# PA 项目管理使用手册

直接在置顶的 PA 对话中描述目标、工作目录、希望得到的产物、限制和日期。日常使用不需要手动运行命令。例如：

> 比较两套数据处理方法。研究经理先确定指标，工程经理用同一组样本验证，最后交付可复现脚本和一页结论。只在本地工作，遇到会影响交付的阻塞再告诉我。

> 汇总还在等我决定的事项，列出每个项目的下一步和最近截止时间。

[角色与路由](managers/ROUTING.md) · [模型选择](managers/MODELS.md) · [本地验收记录](pilot/FRAMEWORK.md)

## 1. 项目、里程碑与任务

本地使用 Python 3.11+ 标准库与 SQLite。首次安装或升级，先在项目目录运行 `python3 board.py list`。该操作会创建或迁移表，旧任务保留历史、归属和依赖，不猜测它们属于哪个项目。旧独立任务仍支持原命令。新项目必须指定唯一牵头角色、目标和验收要求。项目优先级 `--priority` 取 1、2、3，1 优先，默认 2。每一类 ID 在全库中唯一，建议带上项目前缀。

下例是可独立运行的临时库演练，模拟三个角色的交接。真实工作时只使用自己的角色。

```sh
demo="$(mktemp -d)/demo.sqlite3"
python3 board.py --db "$demo" --role personal project tools engineering "制作比较工具" "输入可追溯，测试通过"
python3 board.py --db "$demo" --role personal milestone plan tools "指标定义"
python3 board.py --db "$demo" --role personal milestone build tools "运行交付"
python3 board.py --db "$demo" --role personal add spec research "指标" "记录单位" --milestone plan
python3 board.py --db "$demo" --role personal add app engineering "工具" "可复现" --milestone build --after spec
python3 board.py --db "$demo" --role research start spec "核查口径"
python3 board.py --db "$demo" --role research submit spec "耗时使用毫秒"
python3 board.py --db "$demo" --role personal accept spec "已核对单位"
python3 board.py --db "$demo" --role personal remember decision units "统一用毫秒" --project tools --source spec
python3 board.py --db "$demo" --role engineering recall --project tools
python3 board.py --db "$demo" --role engineering start app "已核对输入"
python3 board.py --db "$demo" --role engineering submit app "提供复现命令和测试记录"
python3 board.py --db "$demo" --role personal accept app "演练验收"
python3 board.py --db "$demo" --role personal finish tools app "核对两项里程碑"
python3 board.py --db "$demo" --role personal watch --hours 24
```

里程碑分组本身不强制串行。依赖使用同项目内一个或多个 `--after ID`，前置任务须先建立。所有里程碑均非空且任务全部验收，牵头人负责的最终任务直接或间接依赖其他所有项目任务，PA 才能用 `finish` 结项。若已有并列交付，新增一张由牵头人整合的最终任务，依赖所有末端任务。

## 2. 授权、验收与返工

下文命令省略 `python3 board.py --role personal` 前缀。经理将角色替换为自己的 `research` 或 `engineering`。角色由调用者声明，在同一台机器上用于防误操作，不提供隔离或身份认证。执行者只给经理交证据，不直接写看板。

- PA 用 `projects [项目ID]` 看项目、里程碑和完成数，用 `list` 看开放任务，`list --all` 含已验收任务。用 `show ID` 读取任务历史，`note ID "运行引用或进展"` 追加记录。派单前核对已有运行和文件。
- 负责人 `start ID "计划"` 后执行并复核，用 `submit ID "产物路径与核验依据"` 送审。PA 核对实际产物，执行 `accept ID "验收依据"` 或 `return ID "具体缺陷"`。退回后重新 start。看板校验流程，证据真实性由经理和 PA 检查。
- 负责人或 PA 使用 `block ID "原因、解阻人和下一步"`。解阻后由负责人重新 start。未验收的上游会阻止下游启动。
- 已验收的输入被推翻，PA 先核对并停止受影响的真实运行，再执行 `reopen ID "失效原因"`。它会撤销结项，把该任务及依赖它的在做、待审、已验收任务退回，并保留依赖、阻塞与历史。仍需按顺序重新验收，同时修订失效记忆、通知已收到错误结论的用户。命令不会自动终止 T3 运行。

## 3. 巡检与期限

每天北京时间 09:00，已配置的 T3 定时任务在 PA 对话中执行 `watch --hours 24`。无风险时要求静默，有阻塞、待验收、退回、检查到期、临近或已过期限、未拆解计划或等待结项时汇报。该命令只读，不启动工作或代替验收。活跃对话中 PA 直接处理交付。未运行的主机、排队或模型服务故障可能延迟提醒。固定巡检无法保证某一时刻的提醒，硬截止需要另设单次排程。

- 各层级创建时都可用 `--due 2027-01-08T17:00:00+08:00`。任务可加 `--check 2027-01-08T15:00:00+08:00`。未指定日期时不虚构时间。上级期限独立报告。
- `dates ID --check clear` 清除任务检查点，也可用 `--due` 更改期限。未提供的选项不变。检查点不得晚于截止，子级不能晚于上级。
- 经授权后用 `revise project 项目ID 时间 "授权依据"` 或 `revise milestone 里程碑ID 时间 "授权依据"` 改期，时间可为 `clear`。延期先改上级，提前先核对下级。改期会记入项目决策。单次 T3 提醒需要同步修改。

## 4. 长期记忆

- `recall` 读取全局偏好，`recall --project ID` 同时读取项目知识与决策。默认按类别和键取最新版本，加 `--history` 查历史。
- PA 用 `remember preference 键 "值" --source "用户原始要求"` 记录明确偏好，用 `remember decision 键 "结论" --project ID --source "依据"` 记录项目决策。
- 经理或 PA 用 `remember knowledge 键 "已核实知识" --project ID --source "文件或任务引用"` 保存知识。纠错时使用相同键追加新版本。记忆是可回查的资料，不赋予新权限。
- 本地数据库以明文保存，请勿记录密码或令牌。移动项目时同时备份数据库与产物，复核环境专属的会话链接与排程。运行 `python3 -m unittest discover -s tests -v` 可在隔离数据库复测。

## 项目交互

用户直接说「聚焦 pa」「回到全局」「谁做的框架验收」「有什么需要我决定」。PA 在本地运行以下命令，前缀均为 `python3 board.py --role personal`。焦点保存在本机共享数据库，所有 PA 会话共享一个焦点。不会清空 T3 聊天历史或切换工作目录。

- 登记长期项目用 `space 别名 目标`，再用 `workspace 别名 环境ID T3项目ID` 登记一个或多个位置。只作索引，不授予权限。每个交付计划用 `bind 别名 计划ID` 关联一次。一个计划只属于一个长期项目。
- `portfolio` 显示开放计划和待决数量。用 `focus pa` 聚焦，`context` 恢复当前计划、任务、最近记忆与待决事项，`unfocus` 返回全局。每组最多五项，more 为真用 `--page 2` 等翻页。摘要有截断，按需查 projects、show 和 recall。重点结论用 remember knowledge 附来源更新。上下文是本地记录，远端状态需另查。
- `expert 任务ID 主题 'T3返回的完整Markdown链接' interactive 证据路径` 按任务与主题登记或更新。访问状态可为 readonly 或 unknown。用 `lookup 框架验收` 匹配主题或任务目标子串，再用 `handoff framework-audit` 取入口。没有记录时查实际交付记录，禁止编造链接。多项匹配时按工作内容让用户选择。
- PA 或任务负责人以自己角色运行 `propose 任务ID 影响 来源`，无需切换焦点。PA 在聚焦项目用 `inbox` 查待决摘要，`change 编号` 核对全文，再用 `resolve 编号 决定 来源` 写入计划决策记忆并关闭提案。拒绝也记录。只记录决定，修改任务、改期、撤回验收另走原流程。日常技术讨论不回传。现有 watch 不读取提案，紧急风险按原规则立即上报。
