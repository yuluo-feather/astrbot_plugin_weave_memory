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

watch([mode, includeAll, () => group.value?.scope_id], () => { void load(); });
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
          个人导出只导出绑定账号自己的数据；群导出仅管理员可用，要求该群已开启共享记忆。导出范围不受当前列表筛选影响。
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
    </template>
  </div>
</template>

<style scoped>
.heading-sparkle { color: var(--weave-accent); }
.group-picker { min-width: 260px; max-width: 420px; }
.stat-label { color: var(--weave-muted); font-size: 12px; }
.stat-value { color: var(--weave-text-strong); font-size: 26px; font-weight: 700; margin-top: 4px; }
</style>
