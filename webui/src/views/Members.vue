<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api, MemberItem, MemoryItem, requestNonce } from "../api/weave";
import { state } from "../store";
import { notify, reportError } from "../toast";

const members = ref<MemberItem[]>([]);
const selectedId = ref("");
const memories = ref<MemoryItem[]>([]);
const loading = ref(false);
const detailLoading = ref(false);
const busy = ref(false);
const error = ref("");
const search = ref("");
const dialogOpen = ref(false);
const dialogAction = ref<"revoke" | "clear">("revoke");
const dialogTarget = ref<MemberItem | null>(null);

const isAdmin = computed(() => Boolean(state.capabilities?.admin));
const canWrite = computed(() => Boolean(state.capabilities?.write && state.capabilities?.admin));
const viewEnabled = computed(() => Boolean(state.capabilities?.view_member_memories));
const selected = computed(
  () => members.value.find((item) => item.scope_id === selectedId.value) ?? null,
);
const filteredMembers = computed(() => {
  const query = search.value.trim().toLowerCase();
  if (!query) return members.value;
  return members.value.filter((item) =>
    [item.subject_id, item.platform, item.tenant_id, item.scope_id]
      .some((text) => String(text).toLowerCase().includes(query)),
  );
});

function consentLabel(value: string): string {
  if (value === "GRANTED") return "已授权";
  if (value === "REVOKED") return "已撤销";
  return "未登记";
}

function consentColor(value: string): string {
  if (value === "GRANTED") return "success";
  if (value === "REVOKED") return "warning";
  return "secondary";
}

async function loadMembers(preferId = ""): Promise<void> {
  if (!isAdmin.value) {
    loading.value = false;
    return;
  }
  loading.value = true;
  error.value = "";
  try {
    members.value = (await api.adminMembers()).items;
    const target = preferId || selectedId.value;
    if (target && members.value.some((item) => item.scope_id === target)) {
      selectedId.value = target;
    } else {
      selectedId.value = members.value[0]?.scope_id ?? "";
    }
    await loadDetail();
  } catch (err) {
    reportError(err);
  } finally {
    loading.value = false;
  }
}

async function loadDetail(): Promise<void> {
  memories.value = [];
  if (!selectedId.value || !viewEnabled.value) return;
  detailLoading.value = true;
  try {
    memories.value = (await api.adminMemberMemories(selectedId.value, { limit: 50 })).items;
  } catch (err) {
    reportError(err);
  } finally {
    detailLoading.value = false;
  }
}

function selectMember(item: MemberItem): void {
  selectedId.value = item.scope_id;
}

function askAction(action: "revoke" | "clear", item: MemberItem): void {
  dialogAction.value = action;
  dialogTarget.value = item;
  dialogOpen.value = true;
}

async function confirmAction(): Promise<void> {
  const target = dialogTarget.value;
  if (!target) return;
  busy.value = true;
  try {
    if (dialogAction.value === "revoke") {
      const nonce = await requestNonce("admin.member.revoke", target.scope_id);
      await api.adminMemberRevoke(target.scope_id, nonce);
      notify("已撤销该成员的个人记忆授权；成员可重新授权恢复");
    } else {
      const nonce = await requestNonce("admin.member.clear", target.scope_id);
      const result = (await api.adminMemberClear(target.scope_id, nonce)) as Record<string, unknown>;
      const deleted = Number(result.deleted_count ?? 0);
      if (result.purged === false) {
        notify(`已清空 ${deleted} 条记忆，但物理擦除未完成，将在下次启动重试`, "warning");
      } else {
        notify(`已清空该成员 ${deleted} 条记忆`);
      }
    }
    dialogOpen.value = false;
    await loadMembers(target.scope_id);
  } catch (err) {
    reportError(err);
  } finally {
    busy.value = false;
  }
}

watch(() => state.capabilities, (caps) => {
  if (caps?.admin) {
    void loadMembers();
  } else if (caps) {
    loading.value = false;
  }
}, { immediate: true });

watch([selectedId, viewEnabled], () => {
  void loadDetail();
});

onMounted(() => {
  if (state.capabilities?.admin) void loadMembers();
});
</script>

<template>
  <div>
    <div class="page-heading">
      <div>
        <h1 class="text-h5">成员记忆 <span class="heading-sparkle" aria-hidden="true">♧</span></h1>
        <p>按平台身份区分个人作用域，只用于治理：可撤销授权或清空，不展示逐人名单给非管理员。</p>
      </div>
      <v-btn v-if="isAdmin" variant="tonal" @click="loadMembers(selectedId)">刷新</v-btn>
    </div>

    <v-card v-if="!isAdmin" class="weave-panel">
      <v-card-text>
        <div class="locked-title">成员记忆只对管理员开放</div>
        <p class="text-medium-emphasis mb-0">
          在插件配置的 <code>api_admin_usernames</code> 中加入你的 Dashboard 用户名后，这里会列出成员个人作用域的状态与计数，并可撤销授权或清空记忆。成员正文默认不可见。
        </p>
      </v-card-text>
    </v-card>

    <template v-else>
      <v-progress-linear v-if="loading" indeterminate color="primary" class="mb-3" />
      <v-alert type="info" variant="tonal" density="compact" class="mb-3">
        管理员默认只能看到成员个人作用域的计数与状态；正文查看由配置
        <code>api_admin_view_member_memories</code> 控制（当前：{{ viewEnabled ? "仅管理员只读可见" : "关闭" }}）。
      </v-alert>

      <div v-if="!members.length && !loading" class="weave-empty">
        还没有成员个人作用域。成员在私聊使用织忆或保存记忆后会出现在这里。
      </div>

      <v-row v-else>
        <v-col cols="12" md="5">
          <v-text-field
            v-model="search"
            label="搜索成员（平台、账号标识或作用域 ID）"
            density="compact"
            variant="outlined"
            clearable
            hide-details
            class="mb-3"
          />
          <v-card class="weave-panel member-list">
            <v-list density="compact" class="list weave-list">
              <v-list-item
                v-for="item in filteredMembers"
                :key="item.scope_id"
                :active="item.scope_id === selectedId"
                :title="item.subject_id"
                :subtitle="`${item.platform} / ${item.tenant_id}`"
                @click="selectMember(item)"
              >
                <template #append>
                  <div class="member-badges">
                    <v-chip size="x-small" :color="consentColor(item.consent_state)" variant="tonal">
                      {{ consentLabel(item.consent_state) }}
                    </v-chip>
                    <v-chip v-if="!item.enabled" size="x-small" color="error" variant="tonal">已永久关闭</v-chip>
                  </div>
                </template>
              </v-list-item>
              <v-list-item v-if="!filteredMembers.length" title="没有匹配的成员" />
            </v-list>
          </v-card>
        </v-col>

        <v-col cols="12" md="7">
          <v-card v-if="selected" class="weave-panel">
            <v-card-title class="d-flex flex-wrap align-center ga-2">
              <span>{{ selected.subject_id }}</span>
              <v-chip size="x-small" :color="consentColor(selected.consent_state)" variant="tonal">
                {{ consentLabel(selected.consent_state) }}
              </v-chip>
              <v-chip v-if="selected.disabled_at" size="x-small" color="error" variant="tonal">已永久关闭</v-chip>
              <v-chip v-if="selected.consent_source" size="x-small" variant="tonal">
                来源：{{ selected.consent_source }}
              </v-chip>
            </v-card-title>
            <v-card-text>
              <div class="member-meta">
                <div><span>平台</span><strong>{{ selected.platform }}</strong></div>
                <div><span>平台实例</span><strong>{{ selected.tenant_id }}</strong></div>
                <div><span>作用域 ID</span><code>{{ selected.scope_id }}</code></div>
                <div><span>最近活动</span><strong>{{ selected.last_activity_at || "暂无" }}</strong></div>
                <div><span>创建时间</span><strong>{{ selected.created_at }}</strong></div>
              </div>
              <div class="member-stats">
                <v-chip variant="tonal">有效 {{ selected.active_count }}</v-chip>
                <v-chip variant="tonal">候选 {{ selected.candidate_count }}</v-chip>
                <v-chip variant="tonal">已归档 {{ selected.archived_count }}</v-chip>
              </div>
              <div class="d-flex flex-wrap ga-2 mt-3 mb-3">
                <v-btn
                  size="small"
                  variant="tonal"
                  color="warning"
                  :disabled="!canWrite || selected.consent_state === 'REVOKED'"
                  @click="askAction('revoke', selected)"
                >撤销授权</v-btn>
                <v-btn
                  size="small"
                  variant="tonal"
                  color="error"
                  :disabled="!canWrite"
                  @click="askAction('clear', selected)"
                >清空记忆</v-btn>
              </div>
              <v-divider class="my-3" />
              <div class="d-flex align-center mb-2">
                <strong>主动记忆</strong>
                <v-spacer />
                <v-progress-circular v-if="detailLoading" size="18" indeterminate />
              </div>
              <div v-if="!viewEnabled" class="text-caption text-medium-emphasis">
                成员正文查看已关闭：可在「设置与维护」开启「管理员查看成员记忆正文」后只读查看；当前仅提供计数、撤销授权与清空。
              </div>
              <div v-else-if="!detailLoading && !memories.length" class="weave-empty">
                该成员当前没有可见的主动记忆。
              </div>
              <v-list v-else density="compact" class="list weave-list">
                <v-list-item
                  v-for="memory in memories"
                  :key="memory.id"
                  :title="memory.content"
                  :subtitle="`${memory.memory_type} · ${memory.status} · ${memory.updated_at}`"
                />
              </v-list>
            </v-card-text>
          </v-card>
          <v-card v-else-if="members.length" class="weave-panel">
            <v-card-text class="text-medium-emphasis">请选择左侧成员查看状态。</v-card-text>
          </v-card>
        </v-col>
      </v-row>
    </template>

    <v-dialog v-model="dialogOpen" max-width="460">
      <v-card>
        <v-card-title>
          {{ dialogAction === "revoke" ? "撤销成员个人记忆授权" : "清空成员个人记忆" }}
        </v-card-title>
        <v-card-text v-if="dialogTarget">
          <template v-if="dialogAction === 'revoke'">
            将撤销成员 <strong>{{ dialogTarget.subject_id }}</strong> 的个人记忆授权：
            后续保存、检索与自动注入立即停止，已有数据保留；成员可自行发送
            <code>/织忆 授权</code> 恢复。
          </template>
          <template v-else>
            将清空成员 <strong>{{ dialogTarget.subject_id }}</strong> 的有效记忆
            {{ dialogTarget.active_count }} 条、候选 {{ dialogTarget.candidate_count }} 条、已归档
            {{ dialogTarget.archived_count }} 条（ledger-first，不可恢复）；不会改变该成员的授权状态。
          </template>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" :disabled="busy" @click="dialogOpen = false">取消</v-btn>
          <v-btn
            :color="dialogAction === 'clear' ? 'error' : 'warning'"
            :loading="busy"
            @click="confirmAction"
          >{{ dialogAction === "clear" ? "确认清空" : "确认撤销" }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.heading-sparkle { color: var(--weave-accent); }
.locked-title { font-size: 15px; font-weight: 650; margin-bottom: 8px; }
.member-list { max-height: 520px; overflow: auto; }
.member-badges { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
.member-meta { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 14px; font-size: 12px; }
.member-meta > div { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.member-meta span { color: var(--weave-muted); }
.member-meta strong, .member-meta code { color: var(--weave-text-strong); overflow-wrap: anywhere; }
.member-stats { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.list { max-height: 300px; overflow: auto; }
@media (max-width: 700px) {
  .member-meta { grid-template-columns: minmax(0, 1fr); }
}
</style>
