<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import { Connection, DataAnalysis, Key, Link, Monitor, Opportunity, SetUp, Tickets, VideoPlay } from "@element-plus/icons-vue";
import { useTaskStore } from "./stores/task";
import { fmtClock } from "./lib/format";
import { useIsMobile } from "./lib/viewport";

const store = useTaskStore();
const route = useRoute();
const isMobile = useIsMobile();

const identityId = computed({
  get: () => store.identity.id,
  set: (v: string) => store.setIdentity(v),
});

/** 手机上只显示编号（如 W1 / mavis-1），桌面显示「编号 · 名称」。 */
function identityLabel(a: { id: string; name: string }): string {
  return isMobile.value ? a.id : `${a.id} · ${a.name}`;
}

const realtimeText = computed(() => {
  switch (store.realtime) {
    case "sse":
      return "实时 · SSE";
    case "polling":
      return "轮询兜底 · 6s";
    case "connecting":
      return "连接中…";
    default:
      return "离线";
  }
});

const realtimeTitle = computed(() => {
  if (store.realtime === "sse") {
    return `SSE 已连接${store.lastEventAt ? ` · 最近事件 ${fmtClock(store.lastEventAt)}` : ""} · 已同步到 #${store.lastSeq}`;
  }
  if (store.realtime === "polling") return "SSE 重连中，当前每 6 秒轮询一次兜底";
  return "正在建立实时连接";
});

/** 手机顶栏空间有限，实时状态只显示两字短标签（完整文案见 title）。 */
const realtimeShort = computed(() => {
  switch (store.realtime) {
    case "sse":
      return "实时";
    case "polling":
      return "轮询";
    case "connecting":
      return "…";
    default:
      return "离线";
  }
});

const showBanner = computed(() => !store.tree && !!store.lastError);

const tokenOpen = ref(false);
const tokenInput = ref("");

function openToken(): void {
  tokenInput.value = store.token;
  tokenOpen.value = true;
}

async function saveToken(): Promise<void> {
  await store.applyToken(tokenInput.value);
  tokenOpen.value = false;
  ElMessage.success(store.lastError ? "令牌已保存，但连接仍失败，请检查令牌是否正确" : "令牌已保存并重新连接");
}

onMounted(() => {
  void store.bootstrap();
});
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand">
        <div class="brand__mark" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
            <path d="M12 3v5M12 8L6 12v3M12 8l6 4v3" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
            <rect x="9.6" y="2" width="4.8" height="4.8" rx="1.4" fill="currentColor" />
            <rect x="3.4" y="14.4" width="5.2" height="5.2" rx="1.5" fill="currentColor" />
            <rect x="15.4" y="14.4" width="5.2" height="5.2" rx="1.5" fill="currentColor" />
          </svg>
        </div>
        <div class="brand__text">
          <span class="brand__name">任务中心</span>
          <span class="brand__sub">Task Center · V2</span>
        </div>
      </div>

      <nav class="topbar__nav topbar__nav--wide" aria-label="主导航">
        <RouterLink to="/overview" class="nav-link" :class="{ 'is-active': route.path === '/overview' }">
          <el-icon :size="15"><DataAnalysis /></el-icon>概览
        </RouterLink>
        <RouterLink to="/" class="nav-link" :class="{ 'is-active': route.path === '/' }">
          <el-icon :size="15"><Tickets /></el-icon>任务树
        </RouterLink>
        <RouterLink to="/improvements" class="nav-link" :class="{ 'is-active': route.path === '/improvements' }">
          <el-icon :size="15"><Opportunity /></el-icon>改进点
        </RouterLink>
        <RouterLink to="/agents" class="nav-link" :class="{ 'is-active': route.path === '/agents' }">
          <el-icon :size="15"><Monitor /></el-icon>执行体与事件
        </RouterLink>
        <RouterLink to="/executors" class="nav-link" :class="{ 'is-active': route.path === '/executors' }">
          <el-icon :size="15"><SetUp /></el-icon>执行体规则
        </RouterLink>
        <RouterLink to="/trigger" class="nav-link" :class="{ 'is-active': route.path === '/trigger' }">
          <el-icon :size="15"><VideoPlay /></el-icon>触发调用
        </RouterLink>
        <RouterLink to="/api-guide" class="nav-link" :class="{ 'is-active': route.path === '/api-guide' }">
          <el-icon :size="15"><Link /></el-icon>接口指南
        </RouterLink>
      </nav>

      <div class="topbar__spacer" />

      <div class="topbar__right">
        <span class="realtime-pill" :class="`realtime-pill--${store.realtime}`" :title="realtimeTitle" role="status">
          <span class="realtime-pill__dot" />
          <span class="realtime-pill__text">{{ realtimeText }}</span>
          <span class="realtime-pill__short">{{ realtimeShort }}</span>
        </span>
        <div class="identity-wrap">
          <span class="identity-wrap__label">当前身份</span>
          <el-select v-model="identityId" class="identity-select" filterable :aria-label="`当前身份：${store.identity.id}`">
            <el-option v-for="a in store.identityCatalog" :key="a.id" :value="a.id" :label="identityLabel(a)">
              <div class="ident-opt">
                <span class="ident-opt__id mono">{{ a.id }}</span>
                <span class="ident-opt__name">{{ a.name }}</span>
                <span class="ident-opt__role">{{ a.role_label }}</span>
              </div>
            </el-option>
          </el-select>
        </div>
        <el-tooltip :content="store.token ? '已配置访问令牌（点击修改）' : '访问令牌（可选，点击设置）'" placement="bottom">
          <button class="icon-ghost-btn" aria-label="设置访问令牌" @click="openToken">
            <el-icon :size="15"><Key /></el-icon>
          </button>
        </el-tooltip>
      </div>
    </header>

    <div v-if="showBanner" class="app-banner">
      <el-alert :title="store.lastError || '无法连接任务中心'" type="error" :closable="false" show-icon />
      <el-button size="small" @click="store.bootstrap()">
        <el-icon style="margin-right: 4px"><Connection /></el-icon>重试连接
      </el-button>
    </div>

    <main class="app-main">
      <router-view />
    </main>

    <!-- 手机端底部标签栏（桌面隐藏） -->
    <nav class="tabbar" aria-label="页面切换">
      <RouterLink to="/overview" class="tab-item" :class="{ 'is-active': route.path === '/overview' }">
        <el-icon :size="20"><DataAnalysis /></el-icon>
        <span>概览</span>
      </RouterLink>
      <RouterLink to="/" class="tab-item" :class="{ 'is-active': route.path === '/' }">
        <el-icon :size="20"><Tickets /></el-icon>
        <span>任务树</span>
      </RouterLink>
      <RouterLink to="/improvements" class="tab-item" :class="{ 'is-active': route.path === '/improvements' }">
        <el-icon :size="20"><Opportunity /></el-icon>
        <span>改进点</span>
      </RouterLink>
      <RouterLink to="/agents" class="tab-item" :class="{ 'is-active': route.path === '/agents' }">
        <el-icon :size="20"><Monitor /></el-icon>
        <span>执行体</span>
      </RouterLink>
      <RouterLink to="/executors" class="tab-item" :class="{ 'is-active': route.path === '/executors' }">
        <el-icon :size="20"><SetUp /></el-icon>
        <span>规则</span>
      </RouterLink>
      <RouterLink to="/trigger" class="tab-item" :class="{ 'is-active': route.path === '/trigger' }">
        <el-icon :size="20"><VideoPlay /></el-icon>
        <span>触发</span>
      </RouterLink>
      <RouterLink to="/api-guide" class="tab-item" :class="{ 'is-active': route.path === '/api-guide' }">
        <el-icon :size="20"><Link /></el-icon>
        <span>接口指南</span>
      </RouterLink>
    </nav>

    <el-dialog v-model="tokenOpen" title="访问令牌" width="460px" append-to-body>
      <p class="token-note">
        若服务端设置了环境变量 <code>TASK_CENTER_TOKEN</code>，请填写相同令牌；未设置时留空即可。令牌只保存在当前浏览器的 localStorage，并通过
        <code>X-TC-Token</code> 请求头发送。
      </p>
      <el-input v-model="tokenInput" type="password" show-password placeholder="访问令牌（留空表示不使用）" @keyup.enter="saveToken" />
      <template #footer>
        <el-button @click="tokenOpen = false">取消</el-button>
        <el-button type="primary" @click="saveToken">保存并重连</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.app-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  max-width: 1700px;
  width: 100%;
  margin: 14px auto 0;
  padding: 0 24px;
}

.app-banner .el-alert {
  flex: 1;
}

.tabbar {
  display: none;
}

/* 手机端才显示的短标签 */
.realtime-pill__short {
  display: none;
}

.ident-opt {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ident-opt__id {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--tc-primary);
  background: var(--tc-primary-soft);
  border-radius: 4px;
  padding: 1px 5px;
  min-width: 58px;
  text-align: center;
}

.ident-opt__name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ident-opt__role {
  font-size: 11px;
  color: var(--tc-faint);
  flex: none;
}

.token-note {
  margin: 0 0 12px;
  font-size: 12.5px;
  color: var(--tc-muted);
  line-height: 1.65;
}

.token-note code {
  font-family: var(--tc-mono);
  font-size: 11.5px;
  background: #f1f4fa;
  border-radius: 4px;
  padding: 1px 5px;
  color: #334155;
}

/* ---------- 手机（≤ 768px） ---------- */
@media (max-width: 768px) {
  .topbar {
    height: 54px;
    gap: 8px;
    padding: 0 12px;
    box-shadow: 0 4px 14px -12px rgba(15, 23, 42, 0.4);
  }

  .topbar__nav--wide {
    display: none;
  }

  .brand {
    gap: 8px;
  }

  .brand__mark {
    width: 30px;
    height: 30px;
    border-radius: 9px;
  }

  .brand__name {
    font-size: 15px;
  }

  .brand__sub {
    display: none;
  }

  .topbar__right {
    gap: 8px;
  }

  /* 实时状态在手机顶栏显示「呼吸点 + 两字短标签」 */
  .realtime-pill {
    height: 28px;
    padding: 0 9px;
    gap: 5px;
    font-size: 11.5px;
  }

  .realtime-pill__text {
    display: none;
  }

  .realtime-pill__short {
    display: inline;
  }

  .identity-select {
    width: 108px;
  }

  .icon-ghost-btn {
    width: 34px;
    height: 34px;
  }

  .app-banner {
    padding: 0 12px;
  }

  /* 底部标签栏 */
  .tabbar {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 70;
    display: flex;
    gap: 4px;
    padding: 6px 8px calc(6px + var(--tc-safe-bottom));
    background: rgba(255, 255, 255, 0.94);
    -webkit-backdrop-filter: saturate(180%) blur(14px);
    backdrop-filter: saturate(180%) blur(14px);
    border-top: 1px solid var(--tc-line);
    box-shadow: 0 -8px 24px -20px rgba(15, 23, 42, 0.35);
  }

  .tab-item {
    flex: 1;
    min-width: 0;
    height: 48px;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    border-radius: 11px;
    color: var(--tc-muted);
    font-size: 11px;
    font-weight: 500;
    transition: background 0.15s, color 0.15s;
  }

  .tab-item.is-active {
    color: var(--tc-primary);
    background: var(--tc-primary-soft);
    font-weight: 600;
  }
}
</style>
