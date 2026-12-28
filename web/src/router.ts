import { createRouter, createWebHashHistory } from "vue-router";

// 用 hash 路由：既能在 http://127.0.0.1:8900/ 直接访问，
// 也能挂在 V2 网关子路径 /p/taskcenter/ 下（无服务端重写依赖）。
const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: "/", name: "tree", component: () => import("./views/TreeView.vue"), meta: { title: "任务树" } },
    { path: "/overview", name: "overview", component: () => import("./views/OverviewView.vue"), meta: { title: "概览" } },
    { path: "/improvements", name: "improvements", component: () => import("./views/ImprovementsView.vue"), meta: { title: "改进点" } },
    { path: "/agents", name: "agents", component: () => import("./views/AgentsView.vue"), meta: { title: "执行体与事件" } },
    { path: "/executors", name: "executors", component: () => import("./views/ExecutorRulesView.vue"), meta: { title: "执行体规则" } },
    { path: "/trigger", name: "trigger", component: () => import("./views/TriggerView.vue"), meta: { title: "触发调用" } },
    { path: "/api-guide", name: "api-guide", component: () => import("./views/ApiGuideView.vue"), meta: { title: "接口指南" } },
    { path: "/:pathMatch(.*)*", redirect: "/" },
  ],
});

router.afterEach((to) => {
  document.title = `${String(to.meta.title || "任务中心")} · 任务中心 · 云匠矩阵 V2`;
});

export default router;
