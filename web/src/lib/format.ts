/** 时间与文本格式化。后端时间为带时区的 ISO 8601 字符串。 */
export function toDate(value?: string | null): Date | null {
  if (!value) return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
}

function pad(n: number): string {
  return n < 10 ? `0${n}` : `${n}`;
}

export function fmtDateTime(value?: string | null): string {
  const d = toDate(value);
  if (!d) return "—";
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fmtShort(value?: string | null): string {
  const d = toDate(value);
  if (!d) return "—";
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fmtClock(value?: string | Date | null): string {
  const d = value instanceof Date ? value : toDate(value);
  if (!d) return "—";
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function relTime(value?: string | null): string {
  const d = toDate(value);
  if (!d) return "—";
  const diff = Date.now() - d.getTime();
  if (diff < 0) return "刚刚";
  const s = Math.floor(diff / 1000);
  if (s < 45) return "刚刚";
  if (s < 3600) return `${Math.max(1, Math.floor(s / 60))} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} 天前`;
  return fmtShort(value);
}

export function ageText(seconds?: number | null): string {
  if (seconds === null || seconds === undefined) return "从未";
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} 秒前`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时前`;
  return `${Math.floor(seconds / 86400)} 天前`;
}

export function initialOf(name?: string | null): string {
  const text = (name || "?").trim();
  if (!text) return "?";
  const m = text.match(/[A-Za-z]/);
  if (m) return m[0].toUpperCase();
  return text.slice(0, 1);
}

export function pct(n: number): string {
  return `${Math.round(n)}%`;
}
