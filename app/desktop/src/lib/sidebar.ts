import type { ConversationSelection } from "../conversations.ts";
import type { Api } from "../api.ts";
import type { SessionListDto, SessionSummaryDto } from "../protocol.ts";

export interface SidebarSessionRow extends SessionSummaryDto {
  transient: boolean;
}

export type SidebarView = "conversations" | "outline" | "research";

export interface SidebarViewState {
  view: SidebarView;
  collapsed: boolean;
}

export const INITIAL_SIDEBAR_VIEW_STATE: SidebarViewState = {
  view: "conversations",
  collapsed: false,
};

/** Clicking the active icon toggles collapse; clicking another icon switches and expands (U6). */
export function selectSidebarView(current: SidebarViewState, target: SidebarView): SidebarViewState {
  if (current.view === target) {
    return { view: current.view, collapsed: !current.collapsed };
  }
  return { view: target, collapsed: false };
}

/** Opening a document selects the outline view without expanding a user-collapsed sidebar (U1, A4). */
export function sidebarStateOnDocumentOpen(current: SidebarViewState): SidebarViewState {
  return { view: "outline", collapsed: current.collapsed };
}

/** Clearing the open document returns the sidebar view to conversations (A5). */
export function sidebarStateOnDocumentCleared(current: SidebarViewState): SidebarViewState {
  return { view: "conversations", collapsed: current.collapsed };
}

export function sidebarRowsForProject(
  projectId: string,
  sessions: readonly SessionSummaryDto[],
  selected: ConversationSelection | null,
  selectedSaved: boolean,
): SidebarSessionRow[] {
  const rows = sessions.map((session) => ({ ...session, transient: false }));
  if (
    selected !== null &&
    selected.projectId === projectId &&
    !selectedSaved &&
    !rows.some((session) => session.sessionId === selected.sessionId)
  ) {
    rows.unshift({
      sessionId: selected.sessionId,
      title: "New conversation",
      turnCount: 0,
      createdAt: null,
      updatedAt: null,
      status: "ready",
      issue: null,
      transient: true,
    });
  }
  return rows;
}

/** The opened project's first page of saved conversations (the backend scans its history). */
export async function loadSelectedProjectHistory(
  projectId: string | null,
  sessionList: Api["sessionList"],
  isCurrent: () => boolean = () => true,
): Promise<SessionListDto | null> {
  if (projectId === null) return null;
  const sessions = await sessionList({ projectId, offset: 0, limit: 50 });
  return isCurrent() ? sessions : null;
}

export function projectDisplayName(rootPath: string): string {
  return rootPath.split(/[\\/]/).filter((part) => part.length > 0).at(-1) ?? rootPath;
}

export function mergeSessionItems(
  current: readonly SessionSummaryDto[],
  next: readonly SessionSummaryDto[],
): SessionSummaryDto[] {
  const bySession = new Map<string, SessionSummaryDto>();
  for (const item of [...current, ...next]) bySession.set(item.sessionId, item);
  return [...bySession.values()];
}

interface StatusEntry {
  status: "進行中" | "受阻" | "未開始" | "已完成" | "已定案" | "已放棄";
  nextStep: string;
  note: string;
  quote: string;
  superseded: boolean;
  source: { conversationId: string; turnId: string; title: string; date: string; turnNumber: number };
}

export interface StatusItem {
  name: string;
  history: StatusEntry[];
}

export interface ResearchReport {
  projectId: string;
  overview: string;
  updatedAt: string | null;
  skipped: string[];
  items: StatusItem[];
}

/** Read the exact records embedded in the project's Markdown, never rendered HTML. */
export function parseResearchReport(markdown: string, projectId: string): ResearchReport {
  const marker = "<!-- research-status\n";
  const offset = markdown.lastIndexOf(marker);
  const invalid = new Error("無法辨識這個專案的 RESEARCH-STATUS.md。");
  if (offset < 0 || !markdown.endsWith("\n-->\n")) throw invalid;
  let saved;
  try {
    saved = JSON.parse(markdown.slice(offset + marker.length, -5));
  } catch {
    throw invalid;
  }
  if (saved?.projectId !== projectId || typeof saved.overview !== "string" ||
      typeof saved.updatedAt !== "string" || !Array.isArray(saved.skipped) ||
      !saved.skipped.every((value: unknown) => typeof value === "string") ||
      !saved.items || typeof saved.items !== "object" || Array.isArray(saved.items)) throw invalid;
  const order = { "進行中": 0, "受阻": 1, "未開始": 2, "已完成": 3, "已定案": 3, "已放棄": 4 };
  const items: StatusItem[] = Object.entries(saved.items).map(([name, history]) => {
    if (!Array.isArray(history) || !history.length || history.some((entry) =>
      !Object.hasOwn(order, entry?.status) || typeof entry.note !== "string" ||
      typeof entry.nextStep !== "string" || typeof entry.quote !== "string" ||
      typeof entry.source?.date !== "string" || typeof entry.source.title !== "string" ||
      !Number.isInteger(entry.source.turnNumber))) throw invalid;
    return { name, history };
  });
  items.sort((a, b) => {
    const left = a.history.at(-1)!;
    const right = b.history.at(-1)!;
    return order[left.status] - order[right.status] || Date.parse(right.source.date) - Date.parse(left.source.date);
  });
  return { projectId, items, overview: saved.overview, skipped: saved.skipped, updatedAt: saved.updatedAt };
}
