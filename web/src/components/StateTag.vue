<script setup lang="ts">
import { computed } from "vue";
import type { Status } from "../types";

const props = defineProps<{ status: Status; label?: string; color?: string }>();

const FALLBACK: Record<string, { label: string; color: string }> = {
  todo: { label: "待开始", color: "#64748b" },
  started: { label: "进行中", color: "#2563eb" },
  blocked: { label: "阻塞", color: "#dc2626" },
  review: { label: "待验收", color: "#d97706" },
  accepted: { label: "已验收", color: "#0891b2" },
  rejected: { label: "已退回", color: "#e11d48" },
  done: { label: "已完成", color: "#16a34a" },
  cancelled: { label: "已取消", color: "#94a3b8" },
};

const label = computed(() => props.label || FALLBACK[props.status]?.label || props.status);
const color = computed(() => props.color || FALLBACK[props.status]?.color || "#64748b");
</script>

<template>
  <span class="state-tag" :style="{ color, backgroundColor: `${color}14`, borderColor: `${color}2e` }">
    <span class="state-tag__dot" :style="{ background: color }" />
    {{ label }}
  </span>
</template>
