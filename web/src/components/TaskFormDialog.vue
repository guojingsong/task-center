<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { api, ApiError } from "../api";
import { useTaskStore } from "../stores/task";

const props = defineProps<{ modelValue: boolean; presetMilestoneId?: string | null }>();
const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void; (e: "created", taskId: string): void }>();

const store = useTaskStore();

const form = reactive({
  milestone_id: "",
  id: "",
  title: "",
  description: "",
  category: "meta",
  assignee: "",
  reviewer: "W2",
  priority: "P1",
  sla_hours: 8 as number | null,
  depends_on: [] as string[],
  write_scope: "",
  refs: "",
  subtasks: "",
});
const submitting = ref(false);
const error = ref("");

const milestoneOptions = computed(() => {
  const out: { id: string; label: string }[] = [];
  for (const ml of store.tree?.mainlines ?? []) {
    for (const ms of ml.children) out.push({ id: ms.id, label: `${ml.name} / ${ms.name}` });
  }
  return out;
});

const assigneeOptions = computed(() => store.agents.filter((a) => a.role === "executor"));
const reviewerOptions = computed(() => store.agents.filter((a) => a.role === "owner" || a.role === "reviewer"));
const dependencyOptions = computed(() => Array.from(store.taskIndex.values()).map((t) => ({ id: t.id, label: `${t.id} · ${t.title}` })));

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    error.value = "";
    submitting.value = false;
    form.milestone_id = "";
    form.id = "";
    form.title = "";
    form.description = "";
    form.category = "meta";
    form.assignee = "";
    form.reviewer = store.agents.find((a) => a.id === "W2") ? "W2" : reviewerOptions.value[0]?.id || "";
    form.priority = "P1";
    form.sla_hours = 8;
    form.depends_on = [];
    form.write_scope = "";
    form.refs = "";
    form.subtasks = "";
    const preferred = props.presetMilestoneId && props.presetMilestoneId !== "all" ? props.presetMilestoneId : "";
    const exists = milestoneOptions.value.some((m) => m.id === preferred);
    form.milestone_id = exists ? preferred : milestoneOptions.value[0]?.id || "";
  },
);

function splitLines(text: string): string[] {
  return text
    .split(/[\n,，;；]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function close(): void {
  if (submitting.value) return;
  emit("update:modelValue", false);
}

async function submit(): Promise<void> {
  error.value = "";
  if (!form.milestone_id) {
    error.value = "请先选择里程碑（若还没有，请先新建里程碑）";
    return;
  }
  if (!form.title.trim()) {
    error.value = "请填写任务标题";
    return;
  }
  submitting.value = true;
  try {
    const payload: Record<string, unknown> = {
      milestone_id: form.milestone_id,
      title: form.title.trim(),
      description: form.description.trim(),
      category: form.category,
      assignee: form.assignee || null,
      reviewer: form.reviewer || null,
      priority: form.priority,
      depends_on: form.depends_on,
      write_scope: splitLines(form.write_scope),
      refs: splitLines(form.refs),
      subtasks: splitLines(form.subtasks).map((title) => ({ title })),
      sla_hours: form.sla_hours ?? null,
    };
    if (form.id.trim()) payload.id = form.id.trim();
    const detail = await api.createTask(store.identity.id, payload);
    submitting.value = false;
    emit("update:modelValue", false);
    await store.refresh();
    emit("created", detail.task.id);
  } catch (e) {
    submitting.value = false;
    error.value = e instanceof ApiError ? e.message : e instanceof Error ? e.message : String(e);
  }
}
</script>

<template>
  <el-dialog :model-value="modelValue" title="新建任务" width="680px" top="6vh" append-to-body destroy-on-close @update:model-value="close">
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="dialog-alert" />
    <el-form label-position="top" @submit.prevent>
      <div class="grid-3">
        <el-form-item label="所属里程碑" required>
          <el-select v-model="form.milestone_id" filterable placeholder="选择里程碑" style="width: 100%">
            <el-option v-for="m in milestoneOptions" :key="m.id" :value="m.id" :label="m.label" />
          </el-select>
        </el-form-item>
        <el-form-item label="任务类别">
          <el-select v-model="form.category" style="width: 100%">
            <el-option v-for="c in store.meta?.categories ?? []" :key="c.value" :value="c.value" :label="c.label" />
          </el-select>
          <div class="field-hint">{{ store.meta?.categories?.find((c) => c.value === form.category)?.desc || "" }}</div>
        </el-form-item>
        <el-form-item label="任务编号（可选，留空自动生成）">
          <el-input v-model="form.id" placeholder="例如 M1-05 / T-101" />
        </el-form-item>
      </div>
      <el-form-item label="标题" required>
        <el-input v-model="form.title" maxlength="120" show-word-limit placeholder="一句话说清楚做完什么可验收" />
      </el-form-item>
      <el-form-item label="说明">
        <el-input v-model="form.description" type="textarea" :rows="2" placeholder="背景、范围、实现提示" />
      </el-form-item>
      <div class="grid-3">
        <el-form-item label="负责人（执行体）">
          <el-select v-model="form.assignee" clearable filterable placeholder="未指派" style="width: 100%">
            <el-option v-for="a in assigneeOptions" :key="a.id" :value="a.id" :label="`${a.id} · ${a.name}`" />
          </el-select>
        </el-form-item>
        <el-form-item label="验收人">
          <el-select v-model="form.reviewer" clearable placeholder="未指派" style="width: 100%">
            <el-option v-for="a in reviewerOptions" :key="a.id" :value="a.id" :label="`${a.id} · ${a.name}`" />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级 / SLA（小时）">
          <div class="inline-fields">
            <el-select v-model="form.priority" style="width: 96px">
              <el-option v-for="p in store.meta?.priorities ?? []" :key="p.value" :value="p.value" :label="p.value" />
            </el-select>
            <el-input-number v-model="form.sla_hours" :min="0.5" :max="720" :step="0.5" :controls="false" placeholder="SLA" style="flex: 1; min-width: 72px" />
          </div>
        </el-form-item>
      </div>
      <el-form-item label="依赖任务（可多选）">
        <el-select v-model="form.depends_on" multiple filterable clearable collapse-tags collapse-tags-tooltip placeholder="前置任务全部完成后才建议开工" style="width: 100%">
          <el-option v-for="t in dependencyOptions" :key="t.id" :value="t.id" :label="t.label" />
        </el-select>
      </el-form-item>
      <div class="grid-2">
        <el-form-item label="写范围（每行一条 glob）">
          <el-input v-model="form.write_scope" type="textarea" :rows="2" placeholder="RS/unified_platform/gateway/**" />
        </el-form-item>
        <el-form-item label="引用（每行一条，卡 / 需求 / 遗留项）">
          <el-input v-model="form.refs" type="textarea" :rows="2" placeholder="P-10&#10;BL-003" />
        </el-form-item>
      </div>
      <el-form-item label="验收项（每行一条，可后补）">
        <el-input v-model="form.subtasks" type="textarea" :rows="3" placeholder="实现主流程&#10;补充单元测试并通过&#10;更新接口文档" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="submitting" @click="close">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">创建任务</el-button>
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

.grid-3 {
  display: grid;
  grid-template-columns: 1fr 1fr 1.15fr;
  gap: 12px;
}

.inline-fields {
  display: flex;
  gap: 8px;
  width: 100%;
}

.field-hint {
  margin-top: 4px;
  font-size: 11px;
  line-height: 1.5;
  color: var(--tc-faint);
}

:deep(.el-input-number .el-input__inner) {
  text-align: left;
}

@media (max-width: 560px) {
  .grid-2,
  .grid-3 {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>
