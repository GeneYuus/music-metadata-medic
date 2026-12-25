export interface StagedAnomalyItem {
  id: number;
  detector_code: string;
  severity: string;
  summary: string;
  folder_rel_path?: string | null;
}

const STORAGE_KEY = 'mm:staged-anomalies:v1';
const EVENT_NAME = 'mm:staged-anomalies-changed';

export function getStagedAnomalies(): StagedAnomalyItem[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as StagedAnomalyItem[]) : [];
  } catch {
    return [];
  }
}

function saveStaged(items: StagedAnomalyItem[]): StagedAnomalyItem[] {
  if (typeof window !== 'undefined') {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
    window.dispatchEvent(new CustomEvent(EVENT_NAME));
  }
  return items;
}

export function addStagedAnomalies(incoming: StagedAnomalyItem[]): StagedAnomalyItem[] {
  const map = new Map<number, StagedAnomalyItem>();
  for (const item of getStagedAnomalies()) map.set(item.id, item);
  for (const item of incoming) map.set(item.id, item);
  return saveStaged(Array.from(map.values()));
}

export function removeStagedAnomaly(id: number): StagedAnomalyItem[] {
  return saveStaged(getStagedAnomalies().filter((x) => x.id !== id));
}

export function clearStagedAnomalies(): void {
  saveStaged([]);
}

export function subscribeStagedAnomalies(onChange: () => void): () => void {
  if (typeof window === 'undefined') return () => {};
  const handler = () => onChange();
  window.addEventListener(EVENT_NAME, handler);
  window.addEventListener('storage', handler);
  return () => {
    window.removeEventListener(EVENT_NAME, handler);
    window.removeEventListener('storage', handler);
  };
}