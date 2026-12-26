<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { Right } from "@element-plus/icons-vue";
import StateTag from "./StateTag.vue";
import { useTaskStore } from "../stores/task";
import { ApiError } from "../api";
import type { ActionDef, TaskNode } from "../types";

const props = defineProps<{ modelValue: boolean; task: TaskNode | null; action: ActionDef | null }>();
const emit = defineEmits<{ (e: "update:modelValue", v: boolean): void; (e: "done"): void }>();

const store = useTaskStore();
const note = ref("");
const reason = ref("");
const refValue = ref("");
const submitting = ref(false);
const error = ref("");

const hint = computed(() => {
  const a = props.action;
  const t = props.task;
  if (!a || !t) return "";
  const hints: Record<string, string> = {
    start: "开始后任务计入在制 WIP，可勾选验收项、上报进度。",
    resume: "阻塞解除，任务回到进行中。",
    rework: "退回后重新开工，原退回原因会清除；必要时可重开验收项。",
    reopen: "已验收任务重新打开（仅主控 / Owner）。",
    block: "标记阻塞后，任务会进入风险清单，直到恢复。",
    submit: t.subtask_total
      ? `提交验收前会检查验收项：当前 ${t.subtask_done}/${t.subtask_total} 项已完成，必须全部完成。`
      : "提交验收后进入待验收，等待验收人判定。",
    accept: "验收通过后进入「已验收」，等待主控合入关闭。",
    reject: "退回返工必须写明原因，原因会展示在任务与时间线上。",
    merge: "填写合入引用（commit SHA 或合并说明）后任务关闭为「已完成」。",
    cancel: "取消后任务进入终态，不可再流转。",
  };
  return hints[a.verb] || "";
});

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      note.value = "";
      reason.value = "";
      refValue.value = "";
      error.value = "";
      submitting.value = false;
    }
  },
);

function close(): void {
  if (submitting.value) return;
  emit("update:modelValue", false);
}

async function submit(): Promise<void> {
  const a = props.action;
  const t = props.task;
  if (!a || !t) return;
  error.value = "";
  if (a.requireReason && !reason.value.trim()) {
    error.value = `「${a.label}」必须填写原因`;
    return;
  }
  submitting.value = true;
  try {
    await store.transition(t.id, a.to, {
      note: note.value.trim(),
      reason: reason.value.trim(),
      ref: a.verb === "merge" && refValue.value.trim() ? refValue.value.trim() : undefined,
    });
    submitting.value = false;
    emit("update:modelValue", false);
    emit("done");
  } catch (e) {
    submitting.value = false;
    if (e instanceof ApiError) error.value = e.message + (e.detail ? `（${JSON.stringify(e.detail)}）` : "");
    else error.value = e instanceof Error ? e.message : String(e);
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="`${action?.label ?? '状态流转'} · ${task?.id ?? ''}`"
    width="480px"
    append-to-body
    destroy-on-close
    :close-on-click-modal="!submitting"
    @update:model-value="close"
  >
    <div v-if="task && action" class="action-dialog">
      <div class="flow">
        <StateTag :status="task.status" :label="task.status_label" :color="task.status_color" />
        <span class="flow__label">{{ action.label }}</span>
        <el-icon :size="14" class="flow__arrow"><Right /></el-icon>
        <StateTag :status="action.to" />
      </div>
      <p class="hint">{{ hint }}</p>
      <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon class="dialog-alert" />

      <el-form label-position="top" @submit.prevent>
        <el-form-item v-if="action.requireReason" label="原因（必填）" required>
          <el-input v-model="reason" type="textarea" :rows="2" placeholder="写明原因，会记入任务时间线与事件流" />
        </el-form-item>
        <el-form-item v-if="action.verb === 'merge'" label="合入引用">
          <el-input v-model="refValue" placeholder="commit SHA 或合并说明（可选）" />
        </el-form-item>
        <el-form-item label="说明（可选）">
          <el-input v-model="note" type="textarea" :rows="2" placeholder="补充说明，例如复跑结果、交付范围" />
        </el-form-item>
      </el-form>
      <div class="actor-line">
        操作者：<span class="mono">{{ store.identity.id }}</span>
        <span class="actor-line__role">{{ store.identity.role_label || store.identity.role }}</span>
      </div>
    </div>
    <template #footer>
      <el-button :disabled="submitting" @click="close">取消</el-button>
      <el-button type="primary" :loading="submitting" @click="submit">{{ action?.label }}</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.action-dialog {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.flow {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px solid var(--tc-line-soft);
  border-radius: 9px;
}

.flow__label {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--tc-muted);
}

.flow__arrow {
  color: var(--tc-faint);
}

.hint {
  margin: 0;
  font-size: 12.5px;
  color: var(--tc-muted);
  line-height: 1.6;
}

.dialog-alert {
  margin-bottom: 2px;
}

.actor-line {
  font-size: 12px;
  color: var(--tc-faint);
}

.actor-line__role {
  margin-left: 6px;
  color: var(--tc-muted);
}
</style>
