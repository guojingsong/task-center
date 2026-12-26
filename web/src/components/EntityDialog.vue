<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { api, ApiError } from "../api";
import { useTaskStore } from "../stores/task";

const props = defineProps<{ modelValue: boolean; kind: "mainline" | "milestone"; presetMainlineId?: string | null }>();
const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void; (e: "done", id: string): void }>();

const store = useTaskStore();
const form = reactive({
  name: "",
  description: "",
  color: "#3451b2",
  owner: "W1",
  mainline_id: "ML-EXEC",
  id: "",
});
const submitting = ref(false);
const error = ref("");

const PRESET_COLORS = ["#3451b2", "#0f766e", "#b45309", "#7c3aed", "#be185d", "#0369a1", "#4d7c0f", "#b91c1c", "#475569"];
const mainlineOptions = computed(() => store.tree?.mainlines ?? []);
const isMainline = computed(() => props.kind === "mainline");

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    error.value = "";
    submitting.value = false;
    form.name = "";
    form.description = "";
    form.color = "#3451b2";
    form.owner = "W1";
    form.id = "";
    const preferred = props.presetMainlineId && props.presetMainlineId !== "all" ? props.presetMainlineId : "";
    form.mainline_id = preferred || mainlineOptions.value[0]?.id || "";
  },
);

function close(): void {
  if (submitting.value) return;
  emit("update:modelValue", false);
}

async function submit(): Promise<void> {
  error.value = "";
  if (!form.name.trim()) {
    error.value = isMainline.value ? "请填写主线名称" : "请填写里程碑名称";
    return;
  }
  if (!isMainline.value && !form.mainline_id) {
    error.value = "请选择所属主线";
    return;
  }
  submitting.value = true;
  try {
    const payload: Record<string, unknown> = { name: form.name.trim(), description: form.description.trim() };
    if (form.id.trim()) payload.id = form.id.trim();
    let created: any;
    if (isMainline.value) {
      payload.color = form.color;
      payload.owner = form.owner;
      created = await api.createMainline(store.identity.id, payload);
    } else {
      payload.mainline_id = form.mainline_id;
      created = await api.createMilestone(store.identity.id, payload);
    }
    submitting.value = false;
    emit("update:modelValue", false);
    await store.refresh();
    emit("done", created.id);
  } catch (e) {
    submitting.value = false;
    error.value = e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e);
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="isMainline ? '新建主线' : '新建里程碑'"
    width="480px"
    append-to-body
    destroy-on-close
    @update:model-value="close"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="dialog-alert" />
    <el-form label-position="top" @submit.prevent>
      <el-form-item v-if="!isMainline" label="所属主线" required>
        <el-select v-model="form.mainline_id" placeholder="选择主线" style="width: 100%">
          <el-option v-for="ml in mainlineOptions" :key="ml.id" :value="ml.id" :label="`${ml.name}（${ml.id}）`" />
        </el-select>
      </el-form-item>
      <el-form-item :label="isMainline ? '主线名称' : '里程碑名称'" required>
        <el-input v-model="form.name" maxlength="80" show-word-limit :placeholder="isMainline ? '例如：任务中心建设线' : '例如：阶段一 · 后端与接口'" @keyup.enter="submit" />
      </el-form-item>
      <el-form-item label="说明">
        <el-input v-model="form.description" type="textarea" :rows="2" placeholder="这条主线 / 里程碑的范围与目标" />
      </el-form-item>
      <el-form-item v-if="isMainline" label="标识色">
        <div class="color-row">
          <button
            v-for="c in PRESET_COLORS"
            :key="c"
            type="button"
            class="color-dot"
            :class="{ 'is-active': form.color === c }"
            :style="{ background: c }"
            :aria-label="c"
            @click="form.color = c"
          />
          <el-input v-model="form.color" size="small" class="color-input" placeholder="#3451b2" />
        </div>
      </el-form-item>
      <div class="grid-2">
        <el-form-item label="编号（可选，留空自动生成）">
          <el-input v-model="form.id" :placeholder="isMainline ? 'ML-01' : 'MS-01'" />
        </el-form-item>
        <el-form-item v-if="isMainline" label="负责人">
          <el-select v-model="form.owner" style="width: 100%">
            <el-option v-for="a in store.identityCatalog" :key="a.id" :value="a.id" :label="`${a.id} · ${a.name}`" />
          </el-select>
        </el-form-item>
      </div>
    </el-form>
    <template #footer>
      <el-button :disabled="submitting" @click="close">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">创建</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.dialog-alert {
  margin-bottom: 12px;
}

.grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.color-row {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.color-dot {
  width: 22px;
  height: 22px;
  border-radius: 7px;
  border: 2px solid transparent;
  cursor: pointer;
  padding: 0;
  outline-offset: 2px;
}

.color-dot.is-active {
  border-color: #fff;
  box-shadow: 0 0 0 2px var(--tc-primary);
}

.color-input {
  width: 96px;
  margin-left: 4px;
}

@media (max-width: 560px) {
  .grid-2 {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>
