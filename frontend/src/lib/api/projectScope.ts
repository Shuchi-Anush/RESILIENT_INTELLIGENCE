export const PROJECT_COOKIE = 'ri_project';
export const PROJECT_CHANGE_EVENT = 'ri-project-change';

export function readProjectId(value: string | undefined): string | undefined {
  return value && /^[a-f0-9]{12}$/.test(value) ? value : undefined;
}

export function scopedApiPath(path: string, projectId: string | undefined): string {
  const project = readProjectId(projectId);
  if (!project || /^\/api\/projects(?:[/?]|$)/.test(path)) return path;
  return '/api/projects/' + project + '/workspace' + path;
}

export function readBrowserProjectId(): string | undefined {
  if (typeof document === 'undefined') return undefined;
  const match = /(?:^|;\s*)ri_project=([^;]+)/.exec(document.cookie);
  return readProjectId(match?.[1]);
}

export function writeBrowserProjectId(projectId: string | undefined): void {
  if (typeof document === 'undefined') return;
  const clean = readProjectId(projectId);
  document.cookie = clean
    ? `${PROJECT_COOKIE}=${clean}; Path=/; SameSite=Strict; Max-Age=31536000`
    : `${PROJECT_COOKIE}=; Path=/; SameSite=Strict; Max-Age=0`;
  window.dispatchEvent(new CustomEvent(PROJECT_CHANGE_EVENT, { detail: clean }));
}

export function subscribeProjectChange(callback: () => void): () => void {
  window.addEventListener(PROJECT_CHANGE_EVENT, callback);
  return () => window.removeEventListener(PROJECT_CHANGE_EVENT, callback);
}
