<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api, groupParams } from "../api/weave";
import { currentGroup, loadBase, state } from "../store";
import { notify, reportError } from "../toast";

const mode = ref<"personal" | "group">("personal");
const includeAll = ref(false);
const payload = ref<Record<string, unknown> | null>(null);
const loading = ref(false);
const error = ref("");
const copied = ref(false);
const importFileName = ref("");
const importPayload = ref<unknown>(null);
const importPreview = ref<Record<string, unknown> | null>(null);
const importResult = ref<Record<string, unknown> | null>(null);
const importError = ref("");
const importBusy = ref(false);
const importInputKey = ref(0);

const bound = computed(() => Boolean(state.capabilities?.bound));
const isAdmin = computed(() => Boolean(state.capabilities?.admin));
const group = computed(() => currentGroup());
const pretty = computed(() => payload.value ? JSON.stringify(payload.value, null, 2) : "");
const counts = computed(() => {
  const memories = payload.value?.memories;
  const total = Array.isArray(memories) ? memories.length : 0;
  const active = Array.isArray(memories)
    ? memories.filter((item) => (item as Record<string, unknown>).status === "ACTIVE").length
    : 0;
  const bodyOmitted = Array.isArray(memories)
    ? memories.filter((item) => (item as Record<string, unknown>).body_omitted === true).length
    : 0;
  return { total, active, bodyOmitted };
});

async function load(): Promise<void> {
  loading.value = true;
  error.value = "";
  copied.value = false;
  try {
    if (mode.value === "personal") {
      if (!bound.value) {
        payload.value = null;
        error.value = "当前 Dashboard 账号尚未绑定平台用户。请先在私聊发送 /织忆 绑定 获取绑定码，在「群个人与绑定」页完成绑定。";
        return;
      }
      payload.value = await api.personalExport(includeAll.value);
    } else {
      if (!isAdmin.value || !group.value) {
        payload.value = null;
        error.value = "群导出需要管理员身份且至少有一个群作用域。";
        return;
      }
      payload.value = await api.groupExport(groupParams(group.value), includeAll.value);
    }
  } catch (err) {
    payload.value = null;
    error.value = String(err);
  } finally {
    loading.value = false;
  }
}

function download(): void {
  if (!payload.value) return;
  const blob = new Blob([pretty.value], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  const scopeName = mode.value === "personal" ? "personal" : `group-${group.value?.group_id ?? "export"}`;
  link.download = `weave-memory-export-${scopeName}-${new Date().toISOString().slice(0, 10)}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  notify("已开始下载导出文件");
}

function copyFallback(text: string): boolean {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.top = "-9999px";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  area.setSelectionRange(0, text.length);
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}

async function copyJson(): Promise<void> {
  if (!payload.value) return;
  let ok = false;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(pretty.value);
      ok = true;
    }
  } catch {
    ok = false;
  }
  if (!ok) ok = copyFallback(pretty.value);
  if (!ok) {
    notify("当前环境不允许写剪贴板，请改用下载", "error");
    return;
  }
  copied.value = true;
  notify("已复制到剪贴板");
  window.setTimeout(() => { copied.value = false; }, 1800);
}

const importEntries = computed(() => {
  const source = (importResult.value ?? importPreview.value)?.entries;
  return Array.isArray(source) ? source as Record<string, unknown>[] : [];
});

function resetImport(): void {
  importFileName.value = "";
  importPayload.value = null;
  importPreview.value = null;
  importResult.value = null;
  importError.value = "";
  importInputKey.value += 1;
}

function onImportFile(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0] ?? null;
  importFileName.value = "";
  importPayload.value = null;
  importPreview.value = null;
  importResult.value = null;
  importError.value = "";
  if (!file) return;
  if (file.size > 5 * 1024 * 1024) {
    importError.value = "导入文件不能超过 5 MiB";
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const parsed = JSON.parse(String(reader.result ?? ""));
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("not object");
      }
      importPayload.value = parsed;
      importFileName.value = file.name;
    } catch {
      importError.value = "文件不是合法的 JSON 导出";
      importPayload.value = null;
    }
  };
  reader.onerror = () => { importError.value = "读取文件失败"; };
  reader.readAsText(file, "utf-8");
}

async function previewImport(): Promise<void> {
  if (!group.value || !importPayload.value) return;
  importBusy.value = true;
  importError.value = "";
  try {
    importPreview.value = await api.importGroupPreview(
      groupParams(group.value), importPayload.value,
    );
    importResult.value = null;
  } catch (err) {
    importPreview.value = null;
    importError.value = String(err);
  } finally {
    importBusy.value = false;
  }
}

async function confirmImport(): Promise<void> {
  if (!group.value || !importPayload.value || !importPreview.value) return;
  importBusy.value = true;
  importError.value = "";
  try {
    importResult.value = await api.importGroup(
      groupParams(group.value), importPayload.value,
    );
    const summary = importResult.value;
    notify(`导入完成：新增 ${String(summary.imported ?? 0)} 条，跳过 ${String(summary.skipped ?? 0)} 条`);
  } catch (err) {
    importError.value = String(err);
  } finally {
    importBusy.value = false;
  }
}

watch([mode, includeAll, () => group.value?.scope_id], () => {
  resetImport();
  void load();
});
onMounted(() => { void loadBase(); void load(); });
</script>

<template>
  <div>
    <div class="page-heading">
      <div>
        <h1 class="text-h5">导出 <span class="heading-sparkle" aria-hidden="true">⇩</span></h1>
        <p>预览并导出当前个人或群作用域的数据；导出不包含账本与凭据。</p>
      </div>
      <v-btn variant="tonal" :disabled="loading" @click="load">重新生成</v-btn>
    </div>

    <v-card class="weave-panel mb-4">
      <v-card-text>
        <div class="d-flex flex-wrap align-center ga-3">
          <v-btn-toggle v-model="mode" mandatory density="compact" variant="outlined" divided>
            <v-btn value="personal">个人导出</v-btn>
            <v-btn value="group" :disabled="!isAdmin">群导出</v-btn>
          </v-btn-toggle>
          <v-select
            v-if="mode === 'group'"
            v-model="state.groupIndex"
            :items="state.groups.map((item, index) => ({ title: `${item.group_id}（${item.platform} / ${item.tenant_id}）`, value: index }))"
            label="选择群作用域"
            density="compact"
            variant="outlined"
            hide-details
            class="group-picker"
          />
          <v-checkbox
            v-model="includeAll"
            label="包含已归档等非 ACTIVE 状态元数据（all）"
            density="compact"
            hide-details
            class="flex-grow-0"
          />
        </div>
        <div class="text-caption text-medium-emphasis mt-2">
          <template v-if="mode === 'personal'">
            导出范围：当前绑定账号的个人作用域{{ includeAll ? "（含已归档等非 ACTIVE 状态元数据）" : "中的 ACTIVE 记忆" }}；不受任何列表筛选影响。
          </template>
          <template v-else>
            导出范围：所选群作用域{{ includeAll ? "（含其他状态元数据）" : "中的 ACTIVE 记忆" }}；仅管理员可用，要求该群已开启共享记忆。
          </template>
          文件可能包含正文，请妥善保管。
        </div>
      </v-card-text>
    </v-card>

    <v-progress-linear v-if="loading" indeterminate color="primary" class="mb-3" />
    <v-alert v-if="error" type="info" variant="tonal" class="mb-3">{{ error }}</v-alert>

    <template v-if="payload && !error">
      <v-row class="mb-1">
        <v-col cols="12" sm="4">
          <v-card class="weave-panel">
            <v-card-text>
              <div class="stat-label">导出记忆</div>
              <div class="stat-value">{{ counts.total }}</div>
            </v-card-text>
          </v-card>
        </v-col>
        <v-col cols="12" sm="4">
          <v-card class="weave-panel">
            <v-card-text>
              <div class="stat-label">有效记忆</div>
              <div class="stat-value">{{ counts.active }}</div>
            </v-card-text>
          </v-card>
        </v-col>
        <v-col cols="12" sm="4">
          <v-card class="weave-panel">
            <v-card-text>
              <div class="stat-label">仅元数据（无正文）</div>
              <div class="stat-value">{{ counts.bodyOmitted }}</div>
            </v-card-text>
          </v-card>
        </v-col>
      </v-row>

      <v-card class="weave-panel">
        <v-card-title class="d-flex flex-wrap align-center ga-2">
          <span>JSON 预览</span>
          <v-chip size="x-small" variant="tonal">
            格式 {{ payload.schema_version ?? "—" }}
          </v-chip>
          <v-spacer />
          <v-btn size="small" variant="tonal" @click="copyJson">
            {{ copied ? "已复制" : "复制 JSON" }}
          </v-btn>
          <v-btn size="small" color="primary" @click="download">下载 JSON</v-btn>
        </v-card-title>
        <v-card-text>
          <pre class="code weave-code">{{ pretty }}</pre>
          <div class="text-caption text-medium-emphasis mt-2">
            文件可能包含记忆正文，请妥善保管；恢复旧备份仍会按账本排除已删除或已撤销授权的内容。
          </div>
        </v-card-text>
      </v-card>

      <v-card v-if="mode === 'group' && isAdmin" class="weave-panel mt-4">
        <v-card-title>群导入（先预检，再确认写入）</v-card-title>
        <v-card-text>
          <p class="text-caption text-medium-emphasis mb-3">
            选择一份织忆导出的 JSON 文件：先执行预检查看将新建、跳过与冲突的条目，确认后再写入所选群作用域。
            写入走导入任务与 ledger-first 审计；个人导入请在私聊使用 <code>/织忆 导入</code> 命令。
          </p>
          <div class="d-flex flex-wrap align-center ga-3">
            <input
              :key="importInputKey"
              type="file"
              accept=".json,application/json"
              class="file-input"
              :disabled="importBusy"
              @change="onImportFile"
            />
            <v-chip v-if="importFileName" size="small" variant="tonal">{{ importFileName }}</v-chip>
            <v-btn
              variant="tonal"
              :disabled="!importPayload || importBusy"
              :loading="importBusy && !importPreview"
              @click="previewImport"
            >预检</v-btn>
            <v-btn
              color="primary"
              :disabled="!importPreview || !importPayload || importBusy"
              :loading="importBusy && !!importPreview"
              @click="confirmImport"
            >确认导入</v-btn>
          </div>
          <v-alert v-if="importError" type="error" variant="tonal" density="compact" class="mt-3">
            {{ importError }}
          </v-alert>
          <template v-if="importPreview">
            <v-alert type="info" variant="tonal" density="compact" class="mt-3">
              预检结果：共 {{ String(importPreview.total ?? 0) }} 条，预计新增
              {{ String(importPreview.imported ?? 0) }} 条，仅元数据
              {{ String(importPreview.metadata_only ?? 0) }} 条，跳过
              {{ String(importPreview.skipped ?? 0) }} 条，冲突
              {{ String(importPreview.conflicts ?? 0) }} 条，失败
              {{ String(importPreview.failed ?? 0) }} 条。确认导入前不会写入数据。
            </v-alert>
          </template>
          <template v-if="importResult">
            <v-alert
              :type="Number(importResult.failed ?? 0) > 0 ? 'warning' : 'success'"
              variant="tonal"
              density="compact"
              class="mt-2"
            >
              导入任务 {{ String(importResult.job_id ?? "—") }}：新增
              {{ String(importResult.imported ?? 0) }} 条，跳过
              {{ String(importResult.skipped ?? 0) }} 条，冲突
              {{ String(importResult.conflicts ?? 0) }} 条，失败
              {{ String(importResult.failed ?? 0) }} 条。
            </v-alert>
          </template>
          <div v-if="importEntries.length" class="weave-table-wrap mt-3">
            <v-table density="compact">
              <thead>
                <tr><th>#</th><th>来源记忆</th><th>结果</th><th>原因</th><th>新记忆 ID</th></tr>
              </thead>
              <tbody>
                <tr v-for="entry in importEntries.slice(0, 50)" :key="String(entry.index)">
                  <td>{{ String(entry.index ?? "") }}</td>
                  <td>{{ String(entry.source_memory_id ?? "—") }}</td>
                  <td>{{ String(entry.outcome ?? "") }}</td>
                  <td>{{ String(entry.reason ?? "") || "—" }}</td>
                  <td>{{ String(entry.memory_id ?? "") || "—" }}</td>
                </tr>
              </tbody>
            </v-table>
            <div v-if="importEntries.length > 50" class="text-caption text-medium-emphasis mt-1">
              仅显示前 50 条，共 {{ importEntries.length }} 条。
            </div>
          </div>
        </v-card-text>
      </v-card>
    </template>
  </div>
</template>

<style scoped>
.heading-sparkle { color: var(--weave-accent); }
.group-picker { min-width: 260px; max-width: 420px; }
.stat-label { color: var(--weave-muted); font-size: 12px; }
.stat-value { color: var(--weave-text-strong); font-size: 26px; font-weight: 700; margin-top: 4px; }
.file-input { font-size: 12px; max-width: 260px; }
</style>
