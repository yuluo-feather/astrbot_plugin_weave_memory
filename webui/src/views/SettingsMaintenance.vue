<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { onBeforeRouteLeave, useRouter } from "vue-router";
import {
  api,
  requestNonce,
  SettingsGroup,
  SettingsItem,
} from "../api/weave";
import { state } from "../store";
import { notify, reportError } from "../toast";

const router = useRouter();
const groups = ref<SettingsGroup[]>([]);
const schema = ref<SettingsItem[]>([]);
const current = ref<Record<string, unknown>>({});
const drafts = reactive<Record<string, unknown>>({});
const dirty = ref<Set<string>>(new Set());
const search = ref("");
const onlyChanged = ref(false);
const openGroups = ref<string[]>([]);

const status = ref<Record<string, unknown> | null>(null);
const statusEntries = computed(() => Object.entries(status.value ?? {}));
const backups = ref<Record<string, unknown>[]>([]);
const backupError = ref("");

const restoreId = ref("");
const restoreMode = ref("merge");
const restoreDry = ref<Record<string, unknown> | null>(null);
const restoreReady = ref(false);
const leaveOpen = ref(false);
const pendingPath = ref("");

const restoreModeOptions = [
  { title: "合并恢复（推荐）：保留现有记忆，补回备份中缺失的内容", value: "merge" },
  { title: "还原恢复：同一 ID 的记忆以备份内容覆盖当前内容", value: "revert" },
  { title: "灾难重建：当前库必须为空，按备份新建当前谱系", value: "disaster-rebuild" },
];

const PROVIDER_KEYS = new Set(["embedding_provider_id", "rerank_provider_id"]);

const STATUS_LABELS: Record<string, string> = {
  schema_version: "数据库结构版本",
  secure_purge_pending: "等待完成物理擦除",
  secure_purge_baseline_done: "已完成首次物理擦除",
  memory_total: "记忆总数",
  candidate_total: "候选记忆数",
  operation_total: "操作审计条数",
  scope_counts: "作用域数量",
  database_bytes: "数据库文件大小",
  index: "关键词索引状态",
};

const scopeLabels: Record<string, string> = {
  PERSONAL: "个人",
  GROUP: "群",
};

const canWrite = computed(() => Boolean(state.capabilities?.write && state.capabilities?.admin));
const schemaByKey = computed(
  () => new Map(schema.value.map((item) => [item.key, item])),
);
const dirtyCount = computed(() => dirty.value.size);
const filteredGroups = computed(() => {
  const query = search.value.trim().toLowerCase();
  const visible = schema.value.filter((item) => {
    const matchesQuery = !query
      || [item.label, item.key, item.description, item.hint]
        .some((text) => String(text ?? "").toLowerCase().includes(query));
    const matchesChanged = !onlyChanged.value || isDirty(item) || isNonDefault(item);
    return matchesQuery && matchesChanged;
  });
  return groups.value
    .map((group) => ({
      ...group,
      items: visible.filter((item) => item.group === group.id),
    }))
    .filter((group) => group.items.length > 0);
});

watch([search, onlyChanged], ([value, changed]) => {
  if (String(value).trim() || changed) {
    openGroups.value = groups.value.map((group) => group.id);
  }
});

function initial(item: SettingsItem): unknown {
  const value = current.value[item.key];
  if (value !== undefined) return value;
  return item.default;
}

function display(item: SettingsItem): unknown {
  if (item.key in drafts) return drafts[item.key];
  const value = initial(item);
  if (item.type === "list") {
    return Array.isArray(value) ? value.join("\n") : "";
  }
  if (item.type === "dict") return JSON.stringify(value ?? {}, null, 2);
  if (value === undefined || value === null) return "";
  return value;
}

function edit(item: SettingsItem, value: unknown): void {
  drafts[item.key] = value;
  dirty.value = new Set(dirty.value).add(item.key);
}

function isDirty(item: SettingsItem): boolean {
  return dirty.value.has(item.key);
}

function discardChanges(): void {
  for (const key of Object.keys(drafts)) delete drafts[key];
  dirty.value = new Set();
}

function sameValue(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (typeof left !== typeof right) return false;
  if (Array.isArray(left) && Array.isArray(right)) {
    return JSON.stringify(left) === JSON.stringify(right);
  }
  if (left && right && typeof left === "object" && typeof right === "object") {
    return JSON.stringify(left) === JSON.stringify(right);
  }
  return false;
}

function isNonDefault(item: SettingsItem): boolean {
  const value = item.key in current.value ? current.value[item.key] : item.default;
  return !sameValue(value, item.default);
}

function draftValue(item: SettingsItem, value: unknown): unknown {
  if (item.type === "list") return Array.isArray(value) ? value.join("\n") : "";
  if (item.type === "dict") return JSON.stringify(value ?? {}, null, 2);
  return value ?? "";
}

function resetItem(item: SettingsItem): void {
  const currentValue = item.key in current.value ? current.value[item.key] : item.default;
  if (sameValue(currentValue, item.default)) {
    delete drafts[item.key];
    const next = new Set(dirty.value);
    next.delete(item.key);
    dirty.value = next;
    return;
  }
  edit(item, draftValue(item, item.default));
}

const PRESETS: { label: string; hint: string; values: Record<string, unknown> }[] = [
  {
    label: "精简",
    hint: "更少注入、更低提取频率，适合低预算或小模型",
    values: {
      personal_max_memories: 2, personal_max_tokens: 256, personal_candidate_limit: 8,
      group_max_memories: 1, group_max_tokens: 128, group_candidate_limit: 4,
      extraction_min_messages: 10, summary_interval_rounds: 20,
    },
  },
  {
    label: "均衡",
    hint: "恢复推荐的默认预算与提取频率",
    values: {
      personal_max_memories: 4, personal_max_tokens: 384, personal_candidate_limit: 12,
      group_max_memories: 2, group_max_tokens: 192, group_candidate_limit: 8,
      extraction_min_messages: 5, summary_interval_rounds: 10,
    },
  },
  {
    label: "详细",
    hint: "更多注入、更频繁沉淀，适合高预算场景",
    values: {
      personal_max_memories: 6, personal_max_tokens: 512, personal_candidate_limit: 16,
      group_max_memories: 3, group_max_tokens: 256, group_candidate_limit: 12,
      extraction_min_messages: 3, summary_interval_rounds: 5,
    },
  },
];

function applyPreset(preset: { label: string; hint: string; values: Record<string, unknown> }): void {
  for (const [key, value] of Object.entries(preset.values)) {
    const item = schemaByKey.value.get(key);
    if (!item) continue;
    edit(item, draftValue(item, value));
  }
  openGroups.value = groups.value.map((group) => group.id);
  notify(`已套用「${preset.label}」预设（${preset.hint}），点击保存后生效`);
}

function parsed(item: SettingsItem): unknown {
  const raw = drafts[item.key];
  if (item.type === "int") {
    const number = Number(raw);
    if (!Number.isFinite(number) || !Number.isInteger(number)) {
      throw new Error(`「${item.label}」必须是整数`);
    }
    return number;
  }
  if (item.type === "float") {
    const number = Number(raw);
    if (!Number.isFinite(number)) {
      throw new Error(`「${item.label}」必须是数字`);
    }
    return number;
  }
  if (item.type === "list") {
    const text = String(raw ?? "").trim();
    if (!text) return [];
    return text.split(/[\n,，]+/).map((part) => part.trim()).filter(Boolean);
  }
  if (item.type === "dict") {
    try {
      const parsedValue = JSON.parse(String(raw ?? "{}"));
      if (!parsedValue || typeof parsedValue !== "object" || Array.isArray(parsedValue)) {
        throw new Error("not object");
      }
      return parsedValue;
    } catch {
      throw new Error(`「${item.label}」需要填写合法的 JSON 对象`);
    }
  }
  return raw;
}

function isProviderKey(key: string): boolean {
  return PROVIDER_KEYS.has(key);
}

function optionsFor(item: SettingsItem): { value: string; label: string }[] {
  const options = (item.options ?? []).map((option) => ({
    value: String(option.value), label: option.label,
  }));
  const value = display(item);
  if (
    value !== undefined && value !== null && value !== ""
    && !options.some((option) => option.value === String(value))
  ) {
    options.push({
      value: String(value),
      label: `${String(value)}（当前配置，未在宿主中找到）`,
    });
  }
  return options;
}

function labelFor(key: string): string {
  return schemaByKey.value.get(key)?.label ?? key;
}

function statusLabel(key: string): string {
  return STATUS_LABELS[key] ?? key;
}

function formatBytes(value: number): string {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 * 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
  return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

function formatStatusValue(key: string, value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (key === "database_bytes" && typeof value === "number") {
    return formatBytes(value);
  }
  if (key === "scope_counts" && value && typeof value === "object") {
    const parts = Object.entries(value as Record<string, unknown>).map(
      ([scope, count]) => `${scopeLabels[scope] ?? scope} ${String(count)} 个`,
    );
    return parts.length ? parts.join(" · ") : "无";
  }
  if (key === "index" && value && typeof value === "object") {
    const index = value as Record<string, unknown>;
    return `${index.healthy ? "正常" : "异常"} · ${String(index.documents ?? 0)} 条文档`;
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

async function load(): Promise<void> {
  try {
    const [schemaPayload, settingsPayload, maintenance] = await Promise.all([
      api.settingsSchema(), api.settings(), api.maintenanceStatus(),
    ]);
    groups.value = schemaPayload.groups ?? [];
    schema.value = (schemaPayload.items ?? []).filter((item) => item.writable);
    current.value = settingsPayload;
    status.value = maintenance;
    for (const key of Object.keys(drafts)) delete drafts[key];
    dirty.value = new Set();
    if (!openGroups.value.length) {
      openGroups.value = groups.value.map((group) => group.id);
    }
  } catch (error) {
    reportError(error);
  }
  await loadBackups();
}

async function loadBackups(): Promise<void> {
  try {
    backups.value = (await api.backups()).items;
    backupError.value = "";
  } catch (error) {
    backups.value = [];
    backupError.value = `备份列表需要配置管理员白名单（api_admin_usernames）：${String(error)}`;
  }
}

async function save(): Promise<void> {
  const values: Record<string, unknown> = {};
  const important: string[] = [];
  try {
    for (const key of dirty.value) {
      const item = schemaByKey.value.get(key);
      if (!item) continue;
      values[key] = parsed(item);
      if (item.important) important.push(key);
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : "请检查输入格式", "error");
    return;
  }
  if (!Object.keys(values).length) return;
  try {
    const nonce = important.length
      ? await requestNonce("settings", [...important].sort().join(","))
      : undefined;
    const result = (await api.updateSettings(values, nonce)) as Record<string, unknown>;
    const reload = (result.reload_required as string[] | undefined) ?? [];
    const reloadLabels = reload.map(labelFor);
    notify(
      reloadLabels.length
        ? `已保存；以下项目需重载插件后生效：${reloadLabels.join("、")}`
        : "已保存并即时生效",
    );
    await load();
  } catch (error) {
    reportError(error);
  }
}

async function createBackup(): Promise<void> {
  try {
    await api.createBackup();
    notify("备份已创建");
    await loadBackups();
  } catch (error) {
    reportError(error);
  }
}

async function reindex(): Promise<void> {
  try {
    await api.reindex();
    notify("索引重建已提交");
    await load();
  } catch (error) {
    reportError(error);
  }
}

async function dryRun(): Promise<void> {
  try {
    restoreDry.value = (await api.restoreBackup({
      backup_id: restoreId.value, mode: restoreMode.value, dry_run: true,
    })) as Record<string, unknown>;
    restoreReady.value = true;
  } catch (error) {
    restoreDry.value = null;
    restoreReady.value = false;
    reportError(error);
  }
}

async function confirmRestore(): Promise<void> {
  if (!restoreReady.value) return;
  try {
    const nonce = await requestNonce("restore", restoreId.value);
    await api.restoreBackup({
      backup_id: restoreId.value, mode: restoreMode.value, confirm: true,
    }, nonce);
    notify("恢复已完成");
    restoreReady.value = false;
    await load();
  } catch (error) {
    reportError(error);
  }
}

onBeforeRouteLeave((to) => {
  if (!dirty.value.size) return true;
  pendingPath.value = to.fullPath;
  leaveOpen.value = true;
  return false;
});

function discardAndLeave(): void {
  const target = pendingPath.value;
  discardChanges();
  leaveOpen.value = false;
  pendingPath.value = "";
  if (target) void router.push(target);
}

function stayOnPage(): void {
  leaveOpen.value = false;
  pendingPath.value = "";
}

onMounted(load);
</script>

<template>
  <div>
    <div class="page-heading"><div><h1 class="text-h5">设置与维护 <span class="heading-sparkle" aria-hidden="true">⚙</span></h1><p>织忆小屋：把运行配置和维护工具收纳在一起，重要操作依然会经过确认。</p></div></div>

    <v-row>
      <v-col cols="12" md="7">
        <v-card class="weave-panel">
          <v-card-title class="d-flex justify-space-between align-center flex-wrap ga-2">
            <span>运行配置</span>
            <div class="d-flex align-center ga-2">
              <v-chip v-if="dirtyCount" size="small" color="primary" variant="tonal">
                {{ dirtyCount }} 项已修改
              </v-chip>
              <v-btn variant="text" size="small" :disabled="!dirtyCount" @click="discardChanges">放弃修改</v-btn>
              <v-btn color="primary" :disabled="!canWrite || !dirtyCount" @click="save">保存</v-btn>
            </div>
          </v-card-title>
          <v-card-subtitle>
            密钥类配置只能通过环境变量设置；标记「重要」的项目保存时需要一次性确认；未标记「即时生效」的项目在保存后需要重载插件。
          </v-card-subtitle>
          <v-card-text>
            <v-text-field
              v-model="search"
              label="搜索设置项（中文名称、说明或配置键）"
              density="compact"
              variant="outlined"
              clearable
              hide-details
              class="mb-3"
            />
            <div class="d-flex flex-wrap align-center ga-2 mb-3">
              <span class="text-caption text-medium-emphasis">快速预设</span>
              <v-btn
                v-for="preset in PRESETS"
                :key="preset.label"
                size="small"
                variant="tonal"
                :disabled="!canWrite"
                :title="preset.hint"
                @click="applyPreset(preset)"
              >{{ preset.label }}</v-btn>
              <v-spacer />
              <v-switch
                v-model="onlyChanged"
                color="primary"
                density="compact"
                hide-details
                inset
                label="只看已修改/非默认"
                class="flex-grow-0"
              />
            </div>
            <div v-if="schema.length === 0" class="weave-empty">暂时没有可编辑的设置项。</div>
            <v-expansion-panels v-model="openGroups" multiple variant="accordion">
              <v-expansion-panel
                v-for="group in filteredGroups"
                :key="group.id"
                :value="group.id"
              >
                <v-expansion-panel-title>
                  <div class="group-heading">
                    <strong>{{ group.title }}</strong>
                    <span>{{ group.description }}</span>
                  </div>
                </v-expansion-panel-title>
                <v-expansion-panel-text>
                  <div
                    v-for="item in group.items"
                    :key="item.key"
                    class="setting-row"
                    :class="{ 'is-dirty': isDirty(item) }"
                  >
                    <div class="setting-label">
                      <div class="setting-label-line">
                        <span class="setting-name">{{ item.label }}</span>
                        <v-chip v-if="item.important" size="x-small" color="warning" variant="tonal">重要</v-chip>
                        <v-chip v-if="item.hot_apply" size="x-small" color="success" variant="tonal">即时生效</v-chip>
                        <v-chip v-if="isDirty(item)" size="x-small" color="primary" variant="tonal">已修改</v-chip>
                        <v-chip v-else-if="isNonDefault(item)" size="x-small" color="info" variant="tonal">非默认</v-chip>
                        <v-btn
                          v-if="isDirty(item) || isNonDefault(item)"
                          size="x-small"
                          variant="text"
                          :disabled="!canWrite"
                          @click="resetItem(item)"
                        >恢复默认</v-btn>
                      </div>
                      <div v-if="item.hint" class="setting-hint">{{ item.hint }}</div>
                      <div v-else-if="item.description" class="setting-hint">{{ item.description }}</div>
                      <code class="setting-key">{{ item.key }}</code>
                    </div>
                    <div class="setting-control">
                      <v-switch
                        v-if="item.type === 'bool'"
                        :model-value="Boolean(display(item))"
                        density="compact"
                        hide-details
                        color="primary"
                        :disabled="!canWrite"
                        @update:model-value="edit(item, $event)"
                      />
                      <v-combobox
                        v-else-if="isProviderKey(item.key)"
                        :model-value="String(display(item) ?? '')"
                        :items="optionsFor(item)"
                        item-title="label"
                        item-value="value"
                        density="compact"
                        variant="outlined"
                        hide-details
                        :disabled="!canWrite"
                        @update:model-value="edit(item, $event)"
                      />
                      <v-select
                        v-else-if="item.options.length"
                        :model-value="display(item)"
                        :items="item.options"
                        item-title="label"
                        item-value="value"
                        density="compact"
                        variant="outlined"
                        hide-details
                        :disabled="!canWrite"
                        @update:model-value="edit(item, $event)"
                      />
                      <v-text-field
                        v-else-if="item.type === 'int' || item.type === 'float'"
                        :model-value="display(item)"
                        type="number"
                        density="compact"
                        variant="outlined"
                        hide-details
                        :disabled="!canWrite"
                        @update:model-value="edit(item, $event)"
                      />
                      <v-textarea
                        v-else-if="item.type === 'list'"
                        :model-value="display(item)"
                        rows="2"
                        auto-grow
                        density="compact"
                        variant="outlined"
                        placeholder="每行填一项，或用逗号分隔"
                        hide-details
                        :disabled="!canWrite"
                        @update:model-value="edit(item, $event)"
                      />
                      <v-textarea
                        v-else-if="item.type === 'dict'"
                        :model-value="display(item)"
                        rows="3"
                        auto-grow
                        density="compact"
                        variant="outlined"
                        placeholder='例如 {"平台|实例|群号": ["管理员ID"]}'
                        hide-details
                        :disabled="!canWrite"
                        @update:model-value="edit(item, $event)"
                      />
                      <v-text-field
                        v-else
                        :model-value="display(item)"
                        density="compact"
                        variant="outlined"
                        hide-details
                        :disabled="!canWrite"
                        @update:model-value="edit(item, $event)"
                      />
                    </div>
                  </div>
                </v-expansion-panel-text>
              </v-expansion-panel>
            </v-expansion-panels>
            <div v-if="schema.length && !filteredGroups.length" class="weave-empty">没有匹配的设置项。</div>
          </v-card-text>
        </v-card>
      </v-col>

      <v-col cols="12" md="5">
        <v-card class="mb-4 weave-panel">
          <v-card-title>维护状态</v-card-title>
          <v-card-text>
            <div v-if="statusEntries.length" class="maintenance-status-list">
              <div v-for="([key, value]) in statusEntries" :key="key" class="maintenance-status-row">
                <span>{{ statusLabel(key) }}</span>
                <strong>{{ formatStatusValue(key, value) }}</strong>
              </div>
            </div>
            <div v-else class="weave-empty">暂时没有维护状态信息。</div>
            <details class="raw-status">
              <summary>查看原始状态数据（排查用）</summary>
              <pre class="code weave-code">{{ JSON.stringify(status ?? {}, null, 2) }}</pre>
            </details>
            <div class="d-flex flex-wrap ga-2 mt-3">
              <v-btn variant="tonal" :disabled="!canWrite" @click="createBackup">创建备份</v-btn>
              <v-btn variant="tonal" color="warning" :disabled="!canWrite" @click="reindex">重建索引</v-btn>
            </div>
          </v-card-text>
        </v-card>

        <v-card class="weave-panel">
          <v-card-title>备份与恢复</v-card-title>
          <v-card-text>
            <div v-if="backupError" class="text-caption text-error mb-2">{{ backupError }}</div>
            <v-list v-else density="compact" class="mb-2">
              <v-list-item
                v-for="item in backups"
                :key="String(item.backup_id)"
                :title="String(item.backup_id)"
                :subtitle="String(item.created_at ?? '')"
                @click="restoreId = String(item.backup_id); restoreReady = false"
              />
              <v-list-item v-if="!backups.length" title="暂无备份" />
            </v-list>
            <v-text-field
              v-model="restoreId"
              label="备份 ID（可点击上方列表选择）"
              density="compact"
              variant="outlined"
            />
            <v-select
              v-model="restoreMode"
              :items="restoreModeOptions"
              item-title="title"
              item-value="value"
              label="恢复模式"
              density="compact"
              variant="outlined"
            />
            <div class="d-flex ga-2">
              <v-btn variant="tonal" :disabled="!canWrite || !restoreId" @click="dryRun">预演恢复</v-btn>
              <v-btn color="error" :disabled="!restoreReady" @click="confirmRestore">确认恢复</v-btn>
            </div>
            <pre v-if="restoreDry" class="code weave-code mt-2">{{ JSON.stringify(restoreDry, null, 2) }}</pre>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <v-dialog v-model="leaveOpen" max-width="420">
      <v-card>
        <v-card-title>有未保存的设置修改</v-card-title>
        <v-card-text>
          还有 {{ dirtyCount }} 项修改尚未保存。离开后这些修改会丢失，确定要离开吗？
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="stayOnPage">继续编辑</v-btn>
          <v-btn color="error" @click="discardAndLeave">放弃并离开</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.heading-sparkle { color: var(--weave-accent); }
.maintenance-status-list { margin-bottom: 12px; }
.maintenance-status-row { display: flex; justify-content: space-between; gap: 12px; padding: 9px 0; border-bottom: 1px dashed var(--weave-line-soft); font-size: 12px; }
.maintenance-status-row span { color: var(--weave-muted); }
.maintenance-status-row strong { color: var(--weave-text-strong); text-align: right; overflow-wrap: anywhere; }
.raw-status { margin-top: 10px; color: var(--weave-muted); font-size: 11px; }
.raw-status summary { cursor: pointer; padding: 5px 0; }
.raw-status pre { margin-top: 8px; }

.group-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  font-size: 13px;
}
.group-heading strong { color: var(--weave-text-strong); }
.group-heading span { color: var(--weave-muted); font-size: 11px; font-weight: 400; }

.setting-row {
  display: grid;
  grid-template-columns: minmax(220px, 1.2fr) minmax(160px, 1fr);
  gap: 12px;
  align-items: start;
  padding: 10px 6px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.15);
  border-radius: 8px;
}
.setting-row.is-dirty { background: var(--weave-accent-soft); }
.setting-row:last-child { border-bottom: 0; }

.setting-label { min-width: 0; }
.setting-label-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.setting-name { color: var(--weave-text-strong); font-size: 13px; font-weight: 650; }
.setting-hint { margin-top: 4px; color: var(--weave-muted); font-size: 11px; line-height: 1.5; }
.setting-key { display: inline-block; margin-top: 4px; color: var(--weave-muted); opacity: .65; font-size: 10px; }
.setting-control { display: flex; align-items: center; min-width: 0; }
.setting-control > * { width: 100%; }

.code {
  white-space: pre-wrap;
  font-size: 12px;
  max-height: 220px;
  overflow: auto;
}

@media (max-width: 960px) {
  .setting-row { grid-template-columns: minmax(0, 1fr); }
}
</style>
