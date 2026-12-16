# Changelog

> 插件包实际版本号以 `metadata.yaml` 为准，`pyproject.toml` 与 README 徽章同步维护。
> 计划书中的阶段编号只用于内部进度参考，不进入版本号与变更日志标题。
> 当前尚未正式发版；正式发布后按实际版本号记录各次发布。以下按功能域汇总当前开发预览已具备的能力。

## 未发布 · 开发预览（v1.0.0-dev.1）

### 个人记忆与授权
- 个人记忆默认登记（`auto_enroll=true`），首次私聊自动登记并发送一次性告知；支持 `/织忆 授权`、`/织忆 撤销授权`、`/织忆 关闭`、显式保存/更新/查询/列表/统计/操作记录。
- 记忆更新使用 `memory_id + expected_revision` 乐观锁；同作用域按规范化内容查重，写入经 `WriteCoordinator` 串行化。
- 删除/清空采用 ledger-first 意图账本与物理擦除，撤销授权或关闭后恢复旧备份不会复活内容。
- Agent 记忆工具：`weave_memory_search/get/list/history` 与 `weave_memory_remember/update`，来源记录插件侧 `evidence_ref`。

### 群共享记忆
- 群管理员开启/关闭/清空/销毁/保存，成员可读当前群记忆；群管理员身份优先由平台角色解析，支持 `group_admin_ids` 回退。
- 群生命周期事件（移出群/群解散）自动关闭群共享；群销毁前自动备份并写 sidecar。

### 自动提取、候选与记忆质量
- 私聊自动提取：分层授权（capture / auto_extract / store_candidate）、敏感前置过滤、候选确认/拒绝/过期归档；未显式撤销时默认开启，群聊不参与自动提取。
- 自动沉淀默认开启：高置信度规则直写 ACTIVE，低置信度进入候选；支持阶段总结、重要性半衰期与近重复整合。

### 混合检索与模型接入
- FTS5 关键词检索基础之上支持向量检索、RRF 融合与 Rerank，默认开启，Provider 缺失或失败时自动回退 FTS。
- 嵌入/重排 Provider 使用 AstrBot 模型选择器配置；保留敏感类别过滤、Provider 调用审计 fail-closed 与失败冷却。
- 向量索引任务队列与后台 worker；Provider 不可用时静默等待，重建失败采用指数退避并在连续失败后暂停。

### 管理控制台（WebUI）与身份绑定
- Vue 3 + Vite + Vuetify 控制台：总览、记忆浏览（含回收站）、历史、来源、检索调试、设置与维护、群个人与绑定。
- 群作用域可写：新建、编辑（乐观锁）、软删除、恢复、彻底删除；设置可写（密钥只读、重要项一次性 nonce）；备份/恢复/重建索引维护操作。
- Dashboard 账号通过私聊 `/织忆 绑定` 6 位一次性绑定码映射到平台身份；个人作用域仅限已绑定本人。
- 写端点要求 `api_admin_usernames` 白名单、CSRF token 与危险操作一次性 nonce。

### 群内个人记忆
- 群管理员总开关 + 全局 kill switch；默认成员随群开关参与并可随时 `/织忆 群个人 撤销`，撤销持久且重开群不复活。
- 可通过 `group_personal_member_opt_in_required=true` 切换为严格逐个授权，重开群递增 epoch 使旧授权失效。
- 凭据/住址/身份号码/财务/健康等敏感类别默认不注入；分类失败按 UNKNOWN 拒绝；单轮注入受条数与 Token 预算限制。

### 导入导出与运维
- 个人与群作用域 JSON/Markdown 导出、v2 JSON 导入、dry-run、断点续跑与按任务回滚。
- ledger-first 备份/恢复（merge / revert / disaster-rebuild）、恢复前快照、restore journal 与维护模式。
- 部署者带外 CLI `scripts/weave_admin.py` 与多实例压力脚本。

### 数据与迁移
- SQLite schema 当前为 v13（v12 跳过未分配）：包含群作用域、提取任务、候选有效期、导入任务、谱系账本、软删除与向量表、WebUI 索引、群个人策略/敏感分类/身份绑定表。
- 迁移前自动生成一致性备份；支持按 schema 版本逐级回滚，并在数据不满足条件时拒绝降级。
