import { createRouter, createWebHistory } from "vue-router";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/", name: "tree", component: () => import("./views/TreeView.vue"), meta: { title: "任务树" } },
    { path: "/agents", name: "agents", component: () => import("./views/AgentsView.vue"), meta: { title: "执行体与事件" } },
    { path: "/api-guide", name: "api-guide", component: () => import("./views/ApiGuideView.vue"), meta: { title: "接口指南" } },
    { path: "/:pathMatch(.*)*", redirect: "/" },
  ],
});

router.afterEach((to) => {
  document.title = `${String(to.meta.title || "任务中心")} · 任务中心 · 云匠矩阵 V2`;
});

export default router;
