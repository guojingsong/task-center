import { onBeforeUnmount, onMounted, readonly, ref, type Ref } from "vue";

/**
 * 响应式媒体查询：组件挂载后开始监听，卸载时自动解除。
 * 断点与 app.css / 各组件内 @media 保持一致，避免两套口径。
 */
export function useMediaQuery(query: string): Readonly<Ref<boolean>> {
  const matches = ref(false);
  let mql: MediaQueryList | null = null;

  const update = (event?: MediaQueryListEvent): void => {
    matches.value = event ? event.matches : !!mql && mql.matches;
  };

  onMounted(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    mql = window.matchMedia(query);
    update();
    mql.addEventListener("change", update);
  });

  onBeforeUnmount(() => {
    mql?.removeEventListener("change", update);
    mql = null;
  });

  return readonly(matches);
}

/** 手机断点（≤ 768px）。 */
export function useIsMobile(): Readonly<Ref<boolean>> {
  return useMediaQuery("(max-width: 768px)");
}
