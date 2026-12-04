<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import type { AdminProps } from "../../domain/roles";
import { api } from "../../api";

const props = defineProps<AdminProps>();
const emit = defineEmits<{ error: [unknown] }>();
type APIKeyRow = { id: number; name: string; masked_key: string; created_at: string; last_used_at: string | null };
const rows = ref<APIKeyRow[]>([]);
const name = ref("");
const loading = ref(false);
const creating = ref(false);
const createdKey = ref("");
const keyDialog = ref(false);

async function load() {
  loading.value = true;
  try { rows.value = await api<APIKeyRow[]>("/api/admin/api-keys", "GET", undefined, props.token); }
  catch (error) { emit("error", error); }
  finally { loading.value = false; }
}

async function create() {
  if (!name.value.trim() || creating.value) return;
  creating.value = true;
  try {
    const result = await api<APIKeyRow & { key: string }>("/api/admin/api-keys", "POST", { name: name.value.trim() }, props.token);
    createdKey.value = result.key;
    keyDialog.value = true;
    name.value = "";
    await load();
  } catch (error) { emit("error", error); }
  finally { creating.value = false; }
}

async function copy(value: string) {
  try { await navigator.clipboard.writeText(value); ElMessage.success("已复制 API Key"); }
  catch { ElMessage.error("复制失败，请检查浏览器剪贴板权限"); }
}

async function remove(row: APIKeyRow) {
  try {
    await ElMessageBox.confirm(`删除“${row.name}”后，使用该 Key 的请求会立即失效。`, "删除 API Key", { type: "warning" });
    await api(`/api/admin/api-keys/${row.id}`, "DELETE", undefined, props.token);
    ElMessage.success("API Key 已删除");
    await load();
  } catch (error) {
    if (error !== "cancel" && error !== "close") emit("error", error);
  }
}

onMounted(load);
</script>

<template>
  <el-card shadow="never" v-loading="loading">
    <template #header>管理员 API Key</template>
    <p class="muted">每个 Key 绑定当前管理员账号。完整 Key 只在创建时显示；请复制后保存到鱼店助手的智能客服设置中。</p>
    <div class="row" style="margin-bottom: 16px">
      <el-input v-model="name" maxlength="80" placeholder="给 Key 起个名称，例如 鱼店助手" style="max-width: 360px" @keyup.enter="create" />
      <el-button type="primary" :loading="creating" :disabled="!name.trim()" @click="create">生成 Key</el-button>
    </div>
    <el-table :data="rows" border stripe row-key="id">
      <el-table-column prop="name" label="名称" min-width="180" />
      <el-table-column prop="masked_key" label="API Key（已脱敏）" min-width="240" />
      <el-table-column label="创建时间" min-width="190"><template #default="{ row }">{{ new Date(row.created_at).toLocaleString() }}</template></el-table-column>
      <el-table-column label="最近使用" min-width="190"><template #default="{ row }">{{ row.last_used_at ? new Date(row.last_used_at).toLocaleString() : "尚未使用" }}</template></el-table-column>
      <el-table-column label="操作" width="110" fixed="right"><template #default="{ row }"><el-button link type="danger" @click="remove(row)">删除</el-button></template></el-table-column>
      <template #empty><el-empty description="还没有 API Key" :image-size="70" /></template>
    </el-table>
  </el-card>

  <el-dialog v-model="keyDialog" title="API Key 已生成" width="620px" :close-on-click-modal="false" @closed="createdKey = ''">
    <el-alert title="请立即复制并妥善保存。关闭此窗口后，系统无法再次显示完整 Key。" type="warning" :closable="false" show-icon />
    <el-input :model-value="createdKey" readonly style="margin-top: 16px">
      <template #append><el-button @click="copy(createdKey)">复制</el-button></template>
    </el-input>
    <template #footer><el-button type="primary" @click="keyDialog = false; createdKey = ''">完成</el-button></template>
  </el-dialog>
</template>
