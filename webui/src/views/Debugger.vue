<script setup lang="ts">
import { computed, ref } from "vue";
import { api, groupParams } from "../api/weave";
import { currentGroup, state } from "../store";
import { reportError } from "../toast";

const query = ref("");
const limit = ref(8);
const result = ref<Record<string, any> | null>(null);
const loading = ref(false);
const group = computed(() => currentGroup());

const REASON_LABELS: Record<string, string> = {
  eligible: "可注入",
  disabled_scope: "作用域未启用",
  consent_revoked: "授权已撤销",
  expired: "已过期",
  not_active: "非有效状态",
};
const OMIT_LABELS: Record<string, string> = {
  max_memories: "超过条数上限",
  token_budget: "超过 Token 预算",
};
const candidates = computed<Record<string, any>[]>(() => result.value?.candidates ?? []);
const injectedSet = computed(() => new Set<string>(result.value?.injected_ids ?? []));
const omittedItems = computed<Record<string, any>[]>(() => result.value?.omitted ?? []);

function reasonLabel(value: unknown): string {
  const key = String(value ?? "");
  return REASON_LABELS[key] ?? (key || "—");
}

function omitLabel(value: unknown): string {
  const key = String(value ?? "");
  return OMIT_LABELS[key] ?? (key || "—");
}

async function run(): Promise<void> {
  if (!group.value || !query.value.trim()) return;
  loading.value = true;
  try {
    result.value = await api.debug({
      ...groupParams(group.value), query: query.value.trim(), limit: limit.value,
    });
  } catch (error) {
    reportError(error);
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div>
    <div class="page-heading">
      <div><h1 class="text-h5">检索调试 <span class="heading-sparkle" aria-hidden="true">⌕</span></h1><p>检索实验室：只读模拟检索，不更新访问时间，不写诊断记录，也不返回个人记忆。</p></div>
    </div>
    <v-card class="mb-4 weave-panel">
      <v-card-text class="d-flex flex-wrap ga-3 align-center">
        <v-select
          v-model="state.groupIndex"
          :items="state.groups"
          item-title="group_id"
          label="群作用域"
          density="compact"
          hide-details
          style="max-width: 240px"
        />
        <v-text-field
          v-model="query"
          label="查询"
          density="compact"
          hide-details
          style="max-width: 420px"
          @keydown.enter="run"
        />
        <v-select
          v-model="limit"
          :items="[5, 8, 12, 20]"
          label="候选上限"
          density="compact"
          hide-details
          style="max-width: 130px"
        />
        <v-btn color="primary" :loading="loading" @click="run">运行</v-btn>
      </v-card-text>
    </v-card>

    <v-card v-if="result" class="weave-panel">
      <v-card-title class="d-flex justify-space-between">
        <span>结果</span>
        <span class="text-caption text-medium-emphasis">约 {{ result.estimated_tokens }} tokens</span>
      </v-card-title>
      <v-card-text>
        <div class="debug-summary">
          <v-chip size="small" variant="tonal" color="success">最终注入 {{ (result.injected_ids ?? []).length }} 条</v-chip>
          <v-chip size="small" variant="tonal">候选 {{ candidates.length }} 条</v-chip>
          <v-chip size="small" variant="tonal" color="warning">预算外 {{ omittedItems.length }} 条</v-chip>
        </div>
        <div class="injected-summary mb-3">
          <span class="summary-label"><span aria-hidden="true">✦</span> 最终注入 ID</span>
          <span>{{ (result.injected_ids ?? []).join(", ") || "无" }}</span>
        </div>
        <div v-if="!candidates.length" class="weave-empty">没有命中的候选，可换个查询或检查群记忆是否开启。</div>
        <div v-else class="weave-table-wrap"><v-table density="compact">
          <thead>
            <tr><th>排名</th><th>ID</th><th>BM25</th><th>结论</th></tr>
          </thead>
          <tbody>
            <tr v-for="candidate in candidates" :key="candidate.id">
              <td>{{ candidate.rank }}</td>
              <td>{{ candidate.id }}</td>
              <td>{{ candidate.bm25_score ?? "—" }}</td>
              <td>
                <v-chip
                  size="x-small"
                  variant="tonal"
                  :color="injectedSet.has(candidate.id) ? 'success' : 'default'"
                >
                  {{ injectedSet.has(candidate.id) ? "已注入" : `未注入 · ${reasonLabel(candidate.filter_reason)}` }}
                </v-chip>
              </td>
            </tr>
          </tbody>
        </v-table></div>
        <details v-if="omittedItems.length" class="omitted-details">
          <summary>查看因预算或条数限制被省略的候选（{{ omittedItems.length }}）</summary>
          <v-table density="compact" class="mt-2">
            <tbody>
              <tr v-for="item in omittedItems" :key="String(item.id)">
                <td>{{ String(item.id) }}</td>
                <td>{{ omitLabel(item.reason) }}</td>
              </tr>
            </tbody>
          </v-table>
        </details>
        <div class="text-caption text-medium-emphasis mt-3">
          调试接口不返回记忆正文；如需查看内容，可按 ID 到「记忆浏览」查看。本页只读，不更新访问时间。
        </div>
      </v-card-text>
    </v-card>
  </div>
</template>

<style scoped>
.heading-sparkle { color: var(--weave-accent); }
.injected-summary { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; padding: 12px 14px; border: 1px solid var(--weave-line); border-radius: 13px; background: var(--weave-soft-panel); color: var(--weave-text); font-size: 12px; overflow-wrap: anywhere; }
.summary-label { color: var(--weave-accent); font-weight: 800; }
.debug-summary { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
.omitted-details { margin-top: 12px; color: var(--weave-muted); font-size: 12px; }
.omitted-details summary { cursor: pointer; }
</style>
