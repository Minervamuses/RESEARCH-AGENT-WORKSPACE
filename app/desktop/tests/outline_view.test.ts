import assert from "node:assert/strict";
import test, { after } from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type ViteDevServer } from "vite";
import { createOutlineTracker, emptyOutlineDocument, parseOutline } from "../src/lib/outline/index.ts";
import {
  INITIAL_SIDEBAR_VIEW_STATE,
  parseResearchReport,
  selectSidebarView,
  sidebarStateOnDocumentCleared,
  sidebarStateOnDocumentOpen,
} from "../src/lib/sidebar.ts";

type OutlineViewModule = typeof import("../src/components/OutlineView.tsx");
type ActivityBarModule = typeof import("../src/components/ActivityBar.tsx");
type SidebarModule = typeof import("../src/components/Sidebar.tsx");

let server: Promise<ViteDevServer> | undefined;
function getServer(): Promise<ViteDevServer> {
  server ??= createServer({
    configFile: false,
    root: new URL("..", import.meta.url).pathname,
    server: { middlewareMode: true, hmr: false, ws: false },
    appType: "custom",
  });
  return server;
}
function loadOutlineView(): Promise<OutlineViewModule> {
  return getServer().then((srv) => srv.ssrLoadModule("/src/components/OutlineView.tsx") as Promise<OutlineViewModule>);
}
function loadActivityBar(): Promise<ActivityBarModule> {
  return getServer().then((srv) => srv.ssrLoadModule("/src/components/ActivityBar.tsx") as Promise<ActivityBarModule>);
}
function loadSidebar(): Promise<SidebarModule> {
  return getServer().then((srv) => srv.ssrLoadModule("/src/components/Sidebar.tsx") as Promise<SidebarModule>);
}
after(async () => { await (await server)?.close(); });

test("OutlineView renders nested hierarchy with aria-level, depth indentation and collapses hidden descendants", async () => {
  const { OutlineView } = await loadOutlineView();
  const outline = parseOutline("paper.md", "# Chapter 1\n## Section A\n### Deep Leaf\n# Chapter 2\n");
  const chapter1Id = outline.roots[0].id;

  const expandedHtml = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: "chapters/paper.md",
    outline,
    collapsedIds: new Set<string>(),
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));
  assert.match(expandedHtml, /paper\.md/);
  assert.match(expandedHtml, /role="tree"/);
  assert.match(expandedHtml, /aria-level="1"/);
  assert.match(expandedHtml, /aria-level="2"/);
  assert.match(expandedHtml, /aria-level="3"/);
  assert.match(expandedHtml, /--outline-depth:0/);
  assert.match(expandedHtml, /--outline-depth:1/);
  assert.match(expandedHtml, /--outline-depth:2/);
  assert.match(expandedHtml, /Deep Leaf/);

  const collapsedHtml = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: "chapters/paper.md",
    outline,
    collapsedIds: new Set([chapter1Id]),
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));
  assert.match(collapsedHtml, /Chapter 1/);
  assert.match(collapsedHtml, /Chapter 2/);
  assert.doesNotMatch(collapsedHtml, /Section A/, "collapsed branch must not render child nodes");
  assert.doesNotMatch(collapsedHtml, /Deep Leaf/, "collapsed branch must not render grandchild nodes");
});

test("OutlineView renders empty states and safely escapes HTML special characters in headings", async () => {
  const { OutlineView } = await loadOutlineView();

  const noDocHtml = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: null,
    outline: emptyOutlineDocument(),
    collapsedIds: new Set<string>(),
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));
  assert.match(noDocHtml, /Open a document to see its outline/);

  const noHeadingsHtml = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: "draft.md",
    outline: parseOutline("draft.md", "Just plain paragraph text without headings."),
    collapsedIds: new Set<string>(),
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));
  assert.match(noHeadingsHtml, /No headings found/);

  const xssOutline = parseOutline("xss.md", "# <script>alert(1)</script> & A < B\n");
  const escapedHtml = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: "xss.md",
    outline: xssOutline,
    collapsedIds: new Set<string>(),
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));
  assert.doesNotMatch(escapedHtml, /<script>alert\(1\)<\/script>/, "raw <script> must never be injected");
  assert.match(escapedHtml, /&lt;script&gt;alert\(1\)&lt;\/script&gt; &amp; A &lt; B/);
});

test("sidebar view state machine handles open, reset, active-icon collapse and expand transitions", () => {
  assert.deepEqual(INITIAL_SIDEBAR_VIEW_STATE, { view: "conversations", collapsed: false });

  // Open document switches to outline while keeping expanded.
  const opened = sidebarStateOnDocumentOpen(INITIAL_SIDEBAR_VIEW_STATE);
  assert.deepEqual(opened, { view: "outline", collapsed: false });

  // Clicking the active icon collapses the sidebar; clicking again expands it.
  const collapsed = selectSidebarView(opened, "outline");
  assert.deepEqual(collapsed, { view: "outline", collapsed: true });
  assert.deepEqual(selectSidebarView(collapsed, "outline"), { view: "outline", collapsed: false });

  // Clicking the other icon while collapsed switches and expands.
  const switchedExpanded = selectSidebarView(collapsed, "conversations");
  assert.deepEqual(switchedExpanded, { view: "conversations", collapsed: false });

  // Opening a document while collapsed switches view to outline but keeps sidebar collapsed (A4).
  const collapsedConv = selectSidebarView(switchedExpanded, "conversations");
  assert.deepEqual(collapsedConv, { view: "conversations", collapsed: true });
  assert.deepEqual(sidebarStateOnDocumentOpen(collapsedConv), { view: "outline", collapsed: true });

  // Clearing the document returns view to conversations (A5).
  assert.deepEqual(sidebarStateOnDocumentCleared(opened), { view: "conversations", collapsed: false });
  assert.deepEqual(sidebarStateOnDocumentCleared({ view: "outline", collapsed: true }), { view: "conversations", collapsed: true });
});

test("ActivityBar and Sidebar SSR preserve brand, backend controls, conversation view and ARIA state", async () => {
  const { ActivityBar } = await loadActivityBar();
  const { Sidebar } = await loadSidebar();
  const { OutlineView } = await loadOutlineView();

  const barExpanded = renderToStaticMarkup(createElement(ActivityBar, {
    view: "conversations",
    collapsed: false,
    onSelectView: () => {},
  }));
  assert.match(barExpanded, /aria-label="Conversations"[^>]*aria-pressed="true"[^>]*aria-expanded="true"/);
  assert.match(barExpanded, /aria-label="Outline"[^>]*aria-pressed="false"[^>]*aria-expanded="false"/);

  const barCollapsed = renderToStaticMarkup(createElement(ActivityBar, {
    view: "outline",
    collapsed: true,
    inert: true,
    onSelectView: () => {},
  }));
  assert.match(barCollapsed, /\binert\b/);
  assert.match(barCollapsed, /aria-label="Outline"[^>]*aria-pressed="false"[^>]*aria-expanded="false"/);
  assert.match(barCollapsed, /is-selected-collapsed/);

  const baseSidebarProps = {
    inert: false,
    phase: "backend-ready" as const,
    snapshot: null,
    hasError: false,
    project: null,
    list: null,
    selected: null,
    selectedSaved: false,
    historyLoaded: false,
    newConversationDisabled: false,
    chooserDisabled: false,
    selectionDisabled: false,
    canStart: false,
    canRestart: true,
    canShutdown: true,
    onCreateConversation: () => {},
    onShowChooser: () => {},
    onSelectConversation: () => {},
    onLoadMore: () => {},
    onOpenMenu: () => {},
    onLifecycle: () => {},
  };

  const convHtml = renderToStaticMarkup(createElement(Sidebar, { ...baseSidebarProps, view: "conversations" }));
  assert.match(convHtml, /Research Agent/);
  assert.match(convHtml, /New conversation/);
  assert.match(convHtml, /Open project/);
  assert.match(convHtml, /Start/);
  assert.match(convHtml, /Restart/);
  assert.match(convHtml, /Shut down/);

  const outlineHtml = renderToStaticMarkup(createElement(Sidebar, {
    ...baseSidebarProps,
    view: "outline",
    outlineContent: createElement(OutlineView, {
      documentPath: "thesis.md",
      outline: parseOutline("thesis.md", "# Chapter 1\n"),
      collapsedIds: new Set<string>(),
      onToggleCollapse: () => {},
      onSelect: () => {},
    }),
  }));
  assert.match(outlineHtml, /Research Agent/, "brand stays visible in outline view");
  assert.match(outlineHtml, /Chapter 1/, "outline content renders in middle section");
  assert.match(outlineHtml, /Start/);
  assert.match(outlineHtml, /Restart/);
  assert.match(outlineHtml, /Shut down/);
  assert.doesNotMatch(outlineHtml, /New conversation/, "conversation list is hidden while outline view is active");
});

test("OutlineView SSR reflects tracker active item and collapsed-ancestor highlight classes", async () => {
  const { OutlineView } = await loadOutlineView();
  const outline = parseOutline("paper.md", "# Chapter 1\n## Section A\n### Leaf\n# Chapter 2\n");
  const [ch1, secA, leaf] = outline.flat;
  const tracker = createOutlineTracker(outline);
  tracker.reportCursorLine(leaf.lineNumber);

  const expandedHtml = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: "paper.md",
    outline,
    collapsedIds: new Set<string>(),
    tracker,
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));
  assert.match(expandedHtml, /aria-current="location"[^>]*data-outline-id="[^"]*leaf/i);
  assert.match(expandedHtml, /outline-row is-active/);
  assert.doesNotMatch(expandedHtml, /is-active-ancestor/);

  const collapsedHtml = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: "paper.md",
    outline,
    collapsedIds: new Set<string>([secA.id]),
    tracker,
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));
  assert.match(collapsedHtml, /outline-row is-active-ancestor/);
  assert.doesNotMatch(collapsedHtml, /outline-row is-active(?=["\s])/);
  assert.doesNotMatch(collapsedHtml, /aria-current="location"/);
  assert.doesNotMatch(collapsedHtml, />Leaf</);
  assert.match(collapsedHtml, new RegExp(ch1.title));
});

test("OutlineView SSR enforces roving tabindex with exactly one tabIndex=0 and valid tree ARIA attributes", async () => {
  const { OutlineView } = await loadOutlineView();
  const outline = parseOutline("paper.md", "# Chapter 1\n## Section A\n### Leaf\n# Chapter 2\n");
  const [, secA] = outline.flat;

  const html = renderToStaticMarkup(createElement(OutlineView, {
    documentPath: "paper.md",
    outline,
    collapsedIds: new Set<string>([secA.id]),
    onToggleCollapse: () => {},
    onSelect: () => {},
  }));

  const tabZeroMatches = html.match(/tabindex="0"/gi) ?? [];
  assert.equal(tabZeroMatches.length, 1, "roving tabindex must expose exactly one tabIndex=0 element in the tree");
  assert.match(html, /role="tree"/);
  assert.match(html, /role="treeitem"[^>]*aria-level="1"[^>]*aria-expanded="true"/);
  assert.match(html, /role="treeitem"[^>]*aria-level="2"[^>]*aria-expanded="false"/);
  assert.match(html, /class="outline-toggle[^"]*"[^>]*tabindex="-1"|tabindex="-1"[^>]*class="outline-toggle/i);
});

test("Research Status uses the same toggle and shows only the open project's evidence", async () => {
  const { ActivityBar } = await loadActivityBar();
  const { ResearchStatusView } = await (await getServer()).ssrLoadModule("/src/components/ResearchStatusView.tsx") as
    typeof import("../src/components/ResearchStatusView.tsx");
  const active = selectSidebarView(INITIAL_SIDEBAR_VIEW_STATE, "research");
  const hidden = selectSidebarView(active, "research");
  assert.equal(hidden.collapsed, true);
  assert.deepEqual(selectSidebarView(hidden, "research"), active);
  assert.equal(sidebarStateOnDocumentOpen(active).view, "outline");
  const rail = renderToStaticMarkup(createElement(ActivityBar, { ...active, onSelectView() {} }));
  assert.match(rail, /aria-label="Outline".*aria-label="Research Status"[^>]*aria-pressed="true"/);
  const report = {
    projectId: "one", overview: "已確認方法章。", updatedAt: "2026-12-12T12:00:00Z", skipped: [],
    items: [{ name: "修改方法章", history: [{
      status: "已完成" as const, nextStep: "順序已確認", note: "完成", quote: "正確", superseded: false,
      source: { title: "檢查<章節>", conversationId: "a", turnId: "b", date: "2026-12-12T12:00:00Z", turnNumber: 2 },
    }] }],
  };
  const props = { report, projectId: "one", updating: false, progress: null, issue: null, disabled: false, onRefresh() {} };
  const render = (projectId: string) => renderToStaticMarkup(createElement(ResearchStatusView, { ...props, projectId }));
  const busy = renderToStaticMarkup(createElement(ResearchStatusView, {
    ...props, updating: true, progress: { completed: 1, total: 3 },
  }));
  assert.match(busy, /<progress.*value="1" max="3".*disabled="".*Refresh.*已確認方法章/);
  const failed = renderToStaticMarkup(createElement(ResearchStatusView, { ...props, issue: "更新失敗" }));
  assert.match(failed, /上次更新.*Refresh.*更新失敗.*已確認方法章/);
  assert.doesNotMatch(failed, /<progress|disabled/);
  assert.match(render("one"), /已確認方法章。.*<details.*修改方法章.*已完成.*順序已確認.*2026-12-12〈檢查&lt;章節&gt;〉第 2 回合.*「正確」/);
  assert.doesNotMatch(render("two"), /方法章|檢查/);
});

test("status file uses project ownership, state order and latest mentions", () => {
  function history(status: string, date: string) {
    return [{ status, note: "記錄", nextStep: "未討論", quote: "", superseded: false,
      source: { title: "提問", turnNumber: 1, date } }];
  }
  const data = {
    projectId: "one", overview: "進行中", updatedAt: "2026-12-12T10:00:00Z", skipped: [],
    items: {
      一: history("受阻", "2026-12-12"), 二: history("已定案", "2026-11-01"),
      三: history("進行中", "2026-12-01"), 四: history("進行中", "2026-12-02"),
      五: history("未開始", "2026-12-12"), 六: history("已完成", "2026-12-01"),
    },
  };
  const markdown = "# 研究進度\n\n<!-- research-status\n" + JSON.stringify(data) + "\n-->\n";
  assert.deepEqual(parseResearchReport(markdown, "one").items.map(({ name }) => name), ["四", "三", "一", "五", "六", "二"]);
  assert.throws(() => parseResearchReport(markdown, "two"));
  assert.throws(() => parseResearchReport("# unrelated", "one"));
});
