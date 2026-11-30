# Forgejo 设计评审开发计划

基线为上游 `dev` 的 `4685cd6b`。本计划延续 tracker 路线图中的 TR-51 至 TR-53。交付后，评审人能把 Prism 图上的线程发布为 Forgejo Issue，在两端继续同一场讨论；硬件仓库的 PR 能在已有 Forgejo Runner 上输出设计差异和 BOM。[既有路线图](../tracker-integration/README.md)

## 对齐基准

| 操作 | 验收结果 |
| --- | --- |
| 管理员连接 Forgejo | 已关联用户保留 OAuth 身份。配置独立机器人凭据后，连接测试显示发布身份，可选择项目仓库或独立的问题仓库。 |
| 评审人发布线程 | 项目规则控制手动发布、按严重度或任务自动发布及发布角色。Issue 包含设计对象、原始提交、Prism 回链和附件，Prism 显示 Issue 链接与同步状态。 |
| 两端继续讨论 | 根评论正文、回复和状态遵循 GitHub 路径的字段权属。双向关闭、重开；Forgejo 用户关单后 Prism 显示关闭。这个动作会影响人工验收，项目须把验收权限安排在相应的工作流中。 |
| 打开或更新 PR | 比较事件中的 base SHA 与 head SHA，导出 head 的 BOM。成功运行可下载同名制品中的 `comparison.json`、`bom.csv`；同步、比较或导出失败反映在作业状态。 |

本期 PR 能力以现有 GitHub 模板为界。自动开 PR、PR 行评、审批和 Release 发布另行立项。[评审模板](../../examples/ci/github-actions/prism-design-review.yml) · [Tracker 字段权属、身份与故障契约](../tracker-integration/CONTRACTS.md)

## 实施顺序

### 1. 用现有 Forgejo 和固件测试 runner 跑一张硬件 PR

在同一实例建小型 KiCad 测试仓库，注册为 Prism 项目。记录实例与 runner 版本、可用标签、作业镜像、Action 来源，以及 runner 到 Prism、Prism 到测试仓库的可达性。沿用现有 runner 和调度标签，使用测试仓库自己的变量和密钥；固件流水线、凭据和连接设备不参与这个作业。

先把现有模板放入测试仓库。在没有 `.forgejo/workflows/` 目录时可直接使用 `.github/workflows/`。保留 PR 触发和三个 CLI 步骤，配置 `PRISM_URL`、`PRISM_PROJECT` 和具备 `api:read`、`design:write` 的 `PRISM_TOKEN`，锁定与服务端匹配的 SDK 版本。核对 Python 3.12、checkout、setup-python 和制品上传。Forgejo 文档要求上传使用 v3 或修补过的 v4，记录实际解析的 Action 来源和版本。对来自外部 fork 的 PR，明确测试密钥可用范围及 Prism 能否取得 head，避免向不受信任的作业提供发布凭据。[工作流发现](https://forgejo.org/docs/latest/user/actions/overview/) · [制品兼容说明](https://forgejo.org/docs/latest/user/actions/advanced-features/#artifacts)

**交付与验收**：首选一份两端可用的模板，加 Forgejo 安装说明。若制品上传或 runner 环境确实需要不同 YAML，则交付 `examples/ci/forgejo/` 示例，保留同样的 CLI 参数和输出。用一张更换器件值的同仓 PR 验证差异与 BOM，再推一个新提交验证运行使用新的 head。下载两份文件，核对具体改动，并在同一提交对验证 GitHub 模板的产物契约。此项可独立交付。

### 2. 接入机器人凭据与项目配置

从 [提供方注册表](../../backend/app/services/trackers/providers.py) 和 [连接服务](../../backend/app/services/trackers/connector_service.py) 入手。当前 Gitea 和 Forgejo 共用 `provider=gitea` 的 OAuth 路径。保留连接 ID、已关联用户及身份令牌，允许管理员为已确认的 Forgejo 实例启用 Issue 能力。明确区分“已关联账号”“凭据已测试”“项目允许发布”；旧连接升级后继续仅关联账号，未经验证的 Gitea 实例保持现有能力。

让机器人凭据走现有加密存储、轮换、暂停与撤销流程。根据目标版本的 OpenAPI 验证读取机器人身份、仓库发现、可见性与 Issue 读写所需的最小权限；连接测试、仓库分页选择和目标变更沿用现有规则。更新 Code hosts 与项目 Issue Tracker 设置，清除基于提供方名称隐藏相关表单的假设。验收覆盖私有与公开目标、可见性未知、凭据撤销、切换目标后须重新确认，以及升级前已关联的账号。[设置界面](../../frontend/src/features/code-hosts/code-hosts-settings.tsx) · [Forgejo API 版本与实例 Swagger](https://forgejo.org/docs/latest/user/api/usage/)

### 3. 实现 Issue 和评论双向同步

- 为 Forgejo 实现 Issue、评论适配器并接入现有 worker、操作队列、收件箱和补扫。分别保存稳定的仓库标识、Issue 标识及显示编号、评论 ID，保留正文操作标记。Issue 列表与事件流均排除 PR 讨论。
- 对照契约覆盖正文分块、标题冲突、标签、已关联用户提及与指派、回复编辑与删除、外部作者归属、关闭与重开。删除本地根评论按现有规则解除关联并保留历史。用目标版本的真实响应验证转移事件、条件读取和指派人数等能力；记录任何影响用户的差异。
- 附件先验证 Forgejo 原生上传、私有仓库访问和撤权行为。若目标版本缺少可用的上传路径，复用 Prism 签名链接及过期、缺密钥处理。在回写 Issue 正文前验证正文标记仍在；保留用户手改标题及其他人的远端内容。
- 将 Forgejo 的原始请求体验签、事件类型和 delivery ID 接到现有 webhook 路由。按部署版本采样事件，测试重复、乱序、机器人回声、断网后轮询补齐和全量补扫。创建 Issue 或评论后丢失响应，通过操作标记恢复；证据不足进入隔离。覆盖 403、404、限流、权限下降、目标转公开及状态冲突。[适配器契约](../../backend/app/services/trackers/contracts.py) · [Webhook 路由](../../backend/app/api/tracker_webhooks.py) · [Forgejo 事件头与签名](https://forgejo.org/docs/latest/user/repository/webhooks/)

**交付与验收**：在现有跨提供方测试中增加 Forgejo fixture，让同一组断言同时约束 GitHub、GitLab 和 Forgejo。补目标版本特有的 webhook、附件及错误响应样例。端到端通过真实设置入口发布设计线程，从两端交替回复、编辑、关闭、重开；重放事件后仍只有一条回复，模拟创建超时后仍只有一个 Issue。核对设计锚点、原始作者、线程回链和公开目标确认。[共享测试入口](../../backend/tests/test_tracker_kit_contract.py) · [故障用例清单](../tracker-integration/fixtures/)

## 合并与交付证据

Actions 示例与 Issue 同步可分别评审。先验证示例；Issue 部分按连接配置、收发适配和用户界面分批实现，待双向链路通过后开放项目发布。实施时同步更新管理员接入、Issue trackers、评论和 CI 文档，列明实际验证的 Forgejo/runner 版本、事件订阅和兼容差异。

| 检查 | 随实现提交的证据 |
| --- | --- |
| 后端与前端回归 | 共享 provider 契约、升级、权限、重复投递与恢复测试；包含 PostgreSQL 的后端套件；连接设置和项目发布的前端测试，以及 lint、scan:gate、build、build:panel。按改动运行 dev 质量门。 |
| 真实 Issue 往返 | 测试 Issue 与对应 Prism 线程、发起提交、操作顺序、双向状态、附件可见性和恢复结果，记录关闭 webhook 后的补齐。 |
| 真实 Actions 作业 | PR、两轮作业、各自的 base/head SHA、可下载的产物与内容核对结果。记录 runner 版本、标签、镜像和 Action 引用，凭据仅以变量名记录。 |

测试机地址、目标测试仓库、实例版本和 runner 标签在联调时填写。此计划不把待运行的检查计为已通过。
