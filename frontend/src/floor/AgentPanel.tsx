import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useId,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type ReactNode,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { preferredWidth, type A2UIEnvelope } from "../a2ui/A2UISurface";
import { envelopeOf } from "../api/conversation";
import type { RunView } from "../api/types";
import { SlidersIcon } from "../components/Icons";
import { DUR, EASE_OUT } from "../motion/curves";
import { loadGsap } from "../motion/gsapMotion";
import { useMotionScope } from "../motion/useMotion";
import type { Decision, DecisionAction } from "../state/approvalDecisions";
import type { ApprovalsState } from "../state/useApprovals";
import { useConversation } from "../state/useConversation";
import type { EarlierConversationsState } from "../state/useEarlierConversations";
import type { Session } from "../state/useSession";
import { AgentComposer } from "./AgentComposer";
import { AgentMenu, focusWhenShown } from "./AgentMenu";
import { useAgentOpener, useAgentReceiver } from "./agentHandoff";
import {
  initialSize,
  narrower,
  panelReducer,
  previewText,
  SIZE_STORAGE_KEY,
  wider,
  withoutRuns,
  type AgentSize,
} from "./agentPanelModel";
import { WORKING_STATES, bayNumber } from "./floorModel";
import { StateMark } from "./StateMark";
import { runMark } from "./runsModel";
import { NewConversationAsk } from "./NewConversation";
import { TurnApproval } from "./TurnApproval";
import { TurnList } from "./TurnList";
import { PANEL_SPOT_KEY } from "./composerSpot";
import { headFrame, useComposerSpot } from "./useComposerSpot";
// The Floor's sheet first: this one builds on its button reset, so it must come after it
import "./floor.css";
import "./agentPanel.styles.css";

/**
 * The agent panel (Floorplan S2, #210; spec §2.5): the owner's one long-running conversation
 * with the main agent, the foreman of the Floor. No threads, no mode toggle, no factory picker.
 *
 * Four sizes (`agentPanelModel.ts`): the pill, the dock at the window's right edge, Wide (glass
 * over the Floor, which dims and goes inert) and Full (beside a rail of the active runs). On a
 * phone every open size is one bottom sheet. A reply that needs room stretches the dock to Wide
 * (`preferredWidth`); the owner's own resize (the size control, the edge, ⌘.) turns that off
 * until the panel is closed. ⌘J closes and opens it. Focus never moves because of a stretch.
 *
 * Reads go through `useConversation` (the contract's `ConversationView` / `TurnView` only).
 * A decision a turn raised is S4's native `ApprovalCard` under that turn (D6), on the same
 * `useApprovals` state as Needs you, so deciding in either place resolves both.
 */
export interface AgentPanelProps {
  session: Session;
  /** The Floor's runs: the run chips' bay numbers and the Full size's rail. */
  runs: RunView[];
  /** The Floor's approvals state (S4): pending cards, this tab's receipts and `decide`. */
  approvals: ApprovalsState;
  /** Hosts a card's link may open (`ConnectionsView.allowed_link_hosts`). */
  allowedHosts: readonly string[];
  /** `AgentView.agent`: the composer waits, with the reason, while the agent isn't ready. */
  agent: { ready: boolean; not_ready_reason: string | null } | null;
  /** The old Chat's hash opened the Floor: start docked. */
  agentDock: boolean;
  /**
   * The first-run stage owns the composer (S6, #224): the panel stays mounted (it takes the
   * stage's first message) but draws nothing, so there is one composer on screen. It appears
   * when the stage hands it that message.
   */
  held?: boolean;
  onFocusRun(runId: string): void;
  onOpenSettings(): void;
  /**
   * False in the validation view (#378): turns show no run chip and no decision card, and Full has
   * no rail of runs. The conversation is the same one, so a switch never remounts the panel.
   */
  developer?: boolean;
  /** A card between the conversation and the composer (#379). Following a link in it uncovers the page. */
  card?: ReactNode;
  /** New conversation (#303), shared with the Agent sheet: the panel reads again on each start. */
  earlier: EarlierConversationsState;
}

const ROOMY = "(min-width: 1180px)";
/** A reply's control the Floor can't do: allowlisted but not offered here, or not allowlisted. */
const UNAVAILABLE = "That action isn't available here.";
const PHONE = "(max-width: 640px)";
const COVERS = new Set<AgentSize>(["wide", "full"]);

function useMedia(query: string, fallback: boolean): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (typeof window.matchMedia !== "function") return () => {};
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    [query]
  );
  return useSyncExternalStore(
    subscribe,
    () => (typeof window.matchMedia === "function" ? window.matchMedia(query).matches : fallback),
    () => fallback
  );
}

function storedSize(): string | null {
  try {
    return window.localStorage.getItem(SIZE_STORAGE_KEY);
  } catch {
    return null;
  }
}

/** The panel's width at a size, in px, for snapping a drag (CSS has the real values). */
function widthOf(size: AgentSize, viewport: number): number {
  if (size === "wide") return Math.min(760, viewport * 0.6);
  if (size === "full") return viewport - 88;
  return 400;
}

/** The open sizes, as the header's segmented control names them (#291). */
const OPEN_SIZES: readonly { size: Exclude<AgentSize, "pill">; word: string; title: string }[] = [
  { size: "dock", word: "Dock", title: "Dock: beside the page" },
  { size: "wide", word: "Wide", title: "Wide: over the page (⌘. steps wider)" },
  { size: "full", word: "Full", title: "Full: the whole window" },
];

/** A window's minimise bar: back to the composer (the pill). */
function CollapseIcon() {
  return (
    <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
      <path d="M3 12.25h10" fill="none" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

/** Six dots: the pill's drag handle. */
function GripIcon() {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
      {[4, 8, 12].flatMap((y) => [6, 10].map((x) => <circle key={`${x}-${y}`} cx={x} cy={y} r="1.25" fill="currentColor" />))}
    </svg>
  );
}

export function AgentPanel({
  session,
  runs,
  approvals,
  allowedHosts,
  agent,
  agentDock,
  held = false,
  developer = true,
  card,
  onFocusRun,
  onOpenSettings,
  earlier,
}: AgentPanelProps) {
  const conversation = useConversation(session);
  // #303: a new conversation started here or in the Agent sheet; the panel starts over on it
  const { started } = earlier;
  const reloadAfterStart = conversation.reload;
  const [asking, setAsking] = useState(false);
  const [askError, setAskError] = useState<string | null>(null);
  useEffect(() => {
    if (started === 0) return;
    void reloadAfterStart();
    // Started here or in the sheet: the question is answered either way
    setAsking(false);
    setAskError(null);
  }, [started, reloadAfterStart]);
  const roomy = useMedia(ROOMY, true);
  const phone = useMedia(PHONE, false);
  const [state, dispatch] = useReducer(panelReducer, null, () => ({
    size: initialSize({ stored: storedSize(), agentDock, roomy }),
    auto: true,
    widenedBy: null,
  }));
  const { size } = state;
  const open = size !== "pill";
  // A question asked in the open panel goes with it when the panel collapses
  useEffect(() => {
    if (open) return;
    setAsking(false);
    setAskError(null);
  }, [open]);
  const panelRef = useRef<HTMLElement | null>(null);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const scope = useMotionScope(panelRef);
  const [now, setNow] = useState(() => Date.now());
  const [announce, setAnnounce] = useState("");

  useEffect(() => void loadGsap(), []);

  // The pill floats where the owner puts it (#265); on a phone it rests along the bottom. Not
  // while held: nothing is drawn to measure, and appearing must measure it
  const floats = size === "pill" && !phone && !held;
  const pill = useComposerSpot({ panelRef, enabled: floats, margin: roomy ? 24 : 16, scope });
  const gripHintId = useId();
  // The open panel moves too, by its header, sideways (#291); Full stays the whole window
  const movable = (size === "dock" || size === "wide") && !phone && !held;
  const placed = useComposerSpot({
    panelRef,
    enabled: movable,
    margin: roomy ? 24 : 16,
    scope,
    storageKey: PANEL_SPOT_KEY,
    isFrame: headFrame,
    lockY: true,
  });
  const headHintId = useId();

  // The first-run composer's message (S6, `agentHandoff.ts`): open to the dock and send it
  // through this one conversation; the composer flies in from where the centre one was (§4.2 #1)
  const handoffFrom = useRef<DOMRect | null>(null);
  const sendTurn = conversation.send;
  useAgentReceiver(
    useCallback(
      async ({ text, from }: { text: string; from: DOMRect | null }) => {
        handoffFrom.current = from;
        dispatch({ type: "open" });
        return sendTurn(text);
      },
      [sendTurn]
    )
  );

  // The owner's open or closed choice survives a reload; Wide and Full are for this reading only
  useEffect(() => {
    try {
      window.localStorage.setItem(SIZE_STORAGE_KEY, open ? "dock" : "pill");
    } catch {
      // Storage unavailable
    }
  }, [open]);

  // The elapsed timer ticks once a second, only while a turn is in flight
  const inFlight = conversation.inFlight;
  useEffect(() => {
    if (!inFlight) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [inFlight]);

  // Stretch on the newest reply, but only on replies that arrive while the panel is up: the
  // history it loads with never moves it
  const newest = useMemo(() => [...conversation.turns].reverse().find((t) => t.role === "agent") ?? null, [conversation.turns]);
  const baseline = useRef<string | null | undefined>(undefined);
  if (baseline.current === undefined && conversation.loaded) {
    baseline.current = newest && newest.status !== "streaming" ? newest.turn_id : null;
  }
  const newestEnvelope = newest ? envelopeOf(newest.surface) : null;
  const newestWidth = newestEnvelope ? preferredWidth(newestEnvelope) : "dock";
  const newestDone = newest !== null && newest.status !== "streaming";
  useEffect(() => {
    if (!newest || baseline.current === undefined || newest.turn_id === baseline.current) return;
    // Never cover the Floor while the owner is working on it: inert would take their focus away
    const floor = panelRef.current?.parentElement?.querySelector(":scope > .fp-stage");
    if (newestWidth === "wide" && floor?.contains(document.activeElement)) return;
    dispatch({ type: "reply", turnId: newest.turn_id, width: newestWidth, done: newestDone });
  }, [newest, newestWidth, newestDone]);

  // "The agent replied." once a reply the owner was waiting on lands
  const waitedOn = useRef<string | null>(null);
  useEffect(() => {
    if (inFlight) waitedOn.current = inFlight.turn_id;
    else if (waitedOn.current) {
      const done = conversation.turns.find((t) => t.turn_id === waitedOn.current);
      waitedOn.current = null;
      setAnnounce(done?.status === "error" ? "The reply didn't finish." : "The agent replied.");
    }
  }, [inFlight, conversation.turns]);

  // Wide and Full (and the phone sheet) cover the Floor: it dims and goes inert
  // Held (the first-run stage owns the composer), it covers nothing; when it appears, it may
  const covers = !held && (COVERS.has(size) || (phone && open));
  useLayoutEffect(() => {
    const floor = panelRef.current?.parentElement?.querySelector<HTMLElement>(":scope > .fp-stage");
    if (!floor) return;
    floor.toggleAttribute("inert", covers);
    if (covers) floor.dataset.agentCover = "";
    else delete floor.dataset.agentCover;
    return () => {
      floor.removeAttribute("inert");
      delete floor.dataset.agentCover;
    };
  }, [covers]);

  // Widening is laid out at the final width at once, then revealed from the right edge with
  // clip-path, so text never reflows per frame (§4.2 #15); narrowing and reduced motion are instant.
  // Narrowing or closing ends a reveal still under way: left running, its clip-path hid the
  // narrower panel's left side, and a press there landed on the Floor below (#309). Keep this
  // effect above the flight's: closing disposes the scope first, then the flight plays
  const shownSize = useRef(size);
  useLayoutEffect(() => {
    const from = shownSize.current;
    shownSize.current = size;
    const el = panelRef.current;
    if (!el || from === size || from === "pill" || phone) return;
    const vw = window.innerWidth;
    const grow = size === "pill" ? 0 : widthOf(size, vw) - widthOf(from, vw);
    if (grow <= 0) {
      scope.dispose();
      return;
    }
    scope.play((gsap) => {
      gsap.fromTo(
        el,
        { clipPath: `inset(0 0 0 ${grow}px)` },
        { clipPath: "inset(0 0 0 0px)", duration: DUR[3], ease: EASE_OUT, clearProps: "clipPath" }
      );
    });
  }, [size, phone, scope]);

  // Hand-off FLIP: from the centre composer's box to this one's, translation only (no text
  // scaling), 420 ms on the one curve; reduced motion skips it (`scope.play`). Opening from the
  // pill and closing to it fly the same way: the pill rests in the window's corner, the dock at
  // its right edge, or each where the owner put it (#265, #291)
  useLayoutEffect(() => {
    const from = handoffFrom.current;
    const foot = panelRef.current?.querySelector<HTMLElement>(".fp-agent-foot");
    if (held || !from || !foot) return;
    handoffFrom.current = null;
    const to = foot.getBoundingClientRect();
    if (!to.width) return;
    scope.play((gsap) => {
      gsap.from(foot, { x: from.left - to.left, y: from.top - to.top, duration: DUR[3], ease: EASE_OUT, clearProps: "transform" });
    });
  }, [open, held, scope]);

  const resize = useCallback((next: AgentSize) => dispatch({ type: "resize", size: next }), []);
  // Where the composer was, for the flight, when this open or close really moves it
  const sizeNow = useRef(size);
  sizeNow.current = size;
  const flyFrom = useCallback(
    (opening: boolean) => {
      if (phone || (sizeNow.current === "pill") !== opening) return;
      const foot = panelRef.current?.querySelector<HTMLElement>(".fp-agent-foot");
      if (foot) handoffFrom.current = foot.getBoundingClientRect();
    },
    [phone]
  );
  const openUp = useCallback(() => {
    flyFrom(true);
    dispatch({ type: "open" });
  }, [flyFrom]);
  const closeDown = useCallback(() => {
    flyFrom(false);
    dispatch({ type: "close" });
  }, [flyFrom]);
  const openPanel = useCallback(() => {
    openUp();
    composerRef.current?.focus();
  }, [openUp]);
  // Home's "Tell the agent what to validate" (#271): the same open as ⌘J, while there is a panel
  useAgentOpener(held ? null : openPanel);

  // ⌘J (Ctrl+J) closes and opens it; ⌘. (Ctrl+.) steps it wider, from Full back to the dock
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey) return;
      const key = e.key.toLowerCase();
      if (key === "j") {
        e.preventDefault();
        if (open) closeDown();
        else openPanel();
      } else if (key === "." && open && !phone) {
        e.preventDefault();
        resize(size === "full" ? "dock" : wider(size));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, phone, size, resize, openPanel, closeDown]);

  // Before showing something on the Floor, get out of its way. A dock the owner moved over the
  // Floor column covers it like a narrow screen's: close to the pill (#291)
  const uncover = useCallback(() => {
    const panel = panelRef.current?.getBoundingClientRect();
    const floor = panelRef.current?.parentElement?.querySelector(".fp-floor")?.getBoundingClientRect();
    const overFloor = placed.moved && !!panel && !!floor && panel.left < floor.right && panel.right > floor.left;
    dispatch({ type: !roomy || phone || overFloor ? "close" : "uncover" });
  }, [roomy, phone, placed.moved]);

  // Focus on the header's grip or Reset position when Full (or a phone) takes them away goes on to
  // the pressed size, not the page (#291)
  const headFocus = useRef(false);
  useLayoutEffect(() => {
    if (movable || !headFocus.current) return;
    headFocus.current = false;
    if (document.activeElement && document.activeElement !== document.body) return;
    const head = panelRef.current;
    (head?.querySelector<HTMLElement>('.fp-agent-size[aria-pressed="true"]') ?? head?.querySelector<HTMLElement>(".fp-agent-head button"))?.focus();
  }, [movable]);
  const trackHeadFocus = {
    onFocus: () => void (headFocus.current = true),
    onBlur: () => void (headFocus.current = false),
  };

  const focusRun = (runId: string) => {
    uncover();
    onFocusRun(runId);
  };

  const { refreshAll, notify, api, csrfToken } = session;
  const reloadConversation = conversation.reload;
  // `decide` refreshes every view; the conversation too, for the runs a decision started
  const { decide } = approvals;
  const decideHere = useCallback(
    async (action: DecisionAction) => {
      const result = await decide(action);
      void reloadConversation();
      return result;
    },
    [decide, reloadConversation]
  );

  // A follow-up a reply offers goes into the composer for the owner to read and send: the
  // agent writes the button and its prompt, so one click never speaks for the owner
  const [prefill, setPrefill] = useState<{ text: string; key: number } | null>(null);
  const onAction = useCallback(
    async (envelope: A2UIEnvelope, action: string, payload: Record<string, unknown>) => {
      if (action === "run_genie_followup") {
        if (typeof payload.prompt !== "string" || !payload.prompt.trim()) return;
        const text = payload.prompt;
        openUp();
        setPrefill((p) => ({ text, key: (p?.key ?? 0) + 1 }));
        return;
      }
      if (action !== "save_preference_suggestion") {
        // The ticket preview does nothing on the Floor (spec §6.4)
        notify(UNAVAILABLE, "err");
        return;
      }
      const reply = await api.conversation.sendSurfaceEvent(envelope, action, payload, csrfToken);
      notify(reply.ok ? "Saved as a suggestion. Review it in Agent settings." : reply.error, reply.ok ? "ok" : "err");
      if (reply.ok) void refreshAll();
    },
    [api, csrfToken, notify, refreshAll, openUp]
  );

  // Edge drag: the panel follows the pointer, then settles on the nearest size
  const [dragWidth, setDragWidth] = useState<number | null>(null);
  const onEdgeDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const right = panelRef.current?.getBoundingClientRect().right ?? window.innerWidth;
    const target = e.currentTarget;
    target.setPointerCapture?.(e.pointerId);
    const vw = window.innerWidth;
    const startX = e.clientX;
    let moved = false;
    const clamp = (x: number) => Math.max(360, Math.min(vw - 88, right - x));
    const move = (ev: PointerEvent) => {
      // A click on the edge is not a resize: only a real drag turns automatic stretching off
      if (!moved && Math.abs(ev.clientX - startX) < 4) return;
      moved = true;
      setDragWidth(clamp(ev.clientX));
    };
    const stop = () => {
      target.removeEventListener("pointermove", move);
      target.removeEventListener("pointerup", up);
      target.removeEventListener("pointercancel", stop);
      target.removeEventListener("lostpointercapture", stop);
      setDragWidth(null);
    };
    const up = (ev: PointerEvent) => {
      stop();
      if (!moved) return;
      const w = clamp(ev.clientX);
      const nearest = (["dock", "wide", "full"] as const).reduce((a, b) =>
        Math.abs(widthOf(b, vw) - w) < Math.abs(widthOf(a, vw) - w) ? b : a
      );
      resize(nearest);
    };
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", up);
    // A touch the system takes over, or a lost capture, ends the drag where it was
    target.addEventListener("pointercancel", stop);
    target.addEventListener("lostpointercapture", stop);
  };

  const notReady = agent && !agent.ready ? (agent.not_ready_reason ?? "The agent isn't ready yet.") : null;
  const preview = newest ? (newest.status === "streaming" ? (newest.activity ?? "Thinking") : previewText(newest)) : null;
  const activeRuns = runs.filter((r) => r.pr === null && WORKING_STATES.has(r.state));

  // A turn from the developer view can name runs and approvals: the validation view has neither
  const turns = useMemo(
    () => (developer ? conversation.turns : conversation.turns.map(withoutRuns)),
    [developer, conversation.turns]
  );
  const empty = conversation.loaded && conversation.turns.length === 0;

  if (held) return null;

  return (
    <>
      {developer && size === "full" && !phone && (
        <nav className="fp-agent-rail" aria-label="Active runs">
          {activeRuns.map((r) => {
            const { mark, word } = runMark(r);
            const bay = bayNumber(r.seq);
            return (
              <button
                key={r.run_id}
                type="button"
                className="fp-agent-rail-run"
                aria-label={`Run ${bay}, ${word}`}
                onClick={() => focusRun(r.run_id)}
              >
                <span className="fp-bay">{bay}</span>
                <StateMark mark={mark} word={word} showWord={false} />
              </button>
            );
          })}
        </nav>
      )}
      <aside
        className="fp-agent"
        aria-label="Agent"
        data-size={size}
        data-dragging={dragWidth !== null || undefined}
        data-floats={floats || undefined}
        data-movable={movable || undefined}
        data-placed={placed.moved || undefined}
        data-moving={pill.moving || placed.moving || undefined}
        ref={panelRef}
        style={{
          ...(floats ? pill.style : placed.style),
          ...(dragWidth !== null ? ({ "--agent-drag-w": `${dragWidth}px` } as CSSProperties) : {}),
        }}
        onPointerDown={(e) => {
          pill.frame.onPointerDown(e);
          placed.frame.onPointerDown(e);
        }}
        onDoubleClick={(e) => {
          pill.frame.onDoubleClick(e);
          placed.frame.onDoubleClick(e);
        }}
        onKeyDown={(e) => {
          if (e.key !== "Escape") return;
          if (COVERS.has(size)) resize("dock");
          else if (phone && open) dispatch({ type: "close" });
        }}
      >
        {open && !phone && (
          <div
            className="fp-agent-edge"
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize the agent panel"
            aria-valuetext={size === "dock" ? "Docked" : size === "wide" ? "Wide" : "Full"}
            tabIndex={0}
            onPointerDown={onEdgeDown}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") resize(wider(size));
              else if (e.key === "ArrowRight") resize(narrower(size));
              else return;
              e.preventDefault();
            }}
          />
        )}

        {open ? (
          <header className="fp-agent-head">
            {movable && (
              <button
                type="button"
                ref={placed.gripRef}
                className="fp-agent-grip"
                aria-label="Move the agent panel"
                aria-describedby={headHintId}
                title="Drag the header to move it. Double-click it to put it back."
                onKeyDown={placed.onGripKeyDown}
                {...trackHeadFocus}
              >
                <GripIcon />
              </button>
            )}
            {movable && (
              <span className="fp-visually-hidden" id={headHintId}>
                Left and right arrow keys move it; with Shift, further.
              </span>
            )}
            <h2 className="fp-agent-title">Agent</h2>
            {placed.moved && (
              <button type="button" className="fp-text-btn fp-agent-reset" onClick={placed.reset} {...trackHeadFocus}>
                Reset position
              </button>
            )}
            <div className="fp-agent-tools">
              {!phone && (
                <div className="fp-agent-sizes" role="group" aria-label="Panel size">
                  {OPEN_SIZES.map((o) => (
                    <button
                      key={o.size}
                      type="button"
                      className="fp-agent-size"
                      aria-pressed={size === o.size}
                      title={o.title}
                      onClick={() => {
                        if (size !== o.size) resize(o.size);
                      }}
                    >
                      {o.word}
                    </button>
                  ))}
                </div>
              )}
              <AgentMenu
                items={[
                  {
                    label: "New conversation…",
                    onSelect: () => {
                      setAskError(null);
                      setAsking(true);
                    },
                  },
                  {
                    label: "Earlier conversations",
                    onSelect: () => {
                      onOpenSettings();
                      focusWhenShown("floor-agent-earlier");
                    },
                  },
                ]}
              />
              <button type="button" className="fp-icon-btn" aria-label="Agent settings" title="Agent settings" onClick={onOpenSettings}>
                <SlidersIcon size={14} />
              </button>
              <button type="button" className="fp-icon-btn" aria-label="Collapse to the composer" title="Collapse to the composer (⌘J)" onClick={closeDown}>
                <CollapseIcon />
              </button>
            </div>
          </header>
        ) : (
          (preview || floats) && (
            <div className="fp-agent-pill-head">
              {floats && (
                <button
                  type="button"
                  ref={pill.gripRef}
                  className="fp-agent-grip"
                  aria-label="Move the agent composer"
                  aria-describedby={gripHintId}
                  title="Drag to move. Double-click to put it back."
                  onKeyDown={pill.onGripKeyDown}
                >
                  <GripIcon />
                </button>
              )}
              {floats && (
                <span className="fp-visually-hidden" id={gripHintId}>
                  Arrow keys move it; with Shift, further.
                </span>
              )}
              {preview && (
                <button type="button" className="fp-agent-preview" title="Open the agent (⌘J)" onClick={openPanel}>
                  <svg className="fp-turn-glyph" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
                    <circle cx="8" cy="8" r="5.25" fill="none" stroke="currentColor" strokeWidth="1.5" />
                    <circle cx="8" cy="8" r="2" fill="currentColor" />
                  </svg>
                  <span className="fp-agent-preview-text">{preview}</span>
                </button>
              )}
              {pill.moved && (
                <button type="button" className="fp-text-btn fp-agent-reset" onClick={pill.reset}>
                  Reset position
                </button>
              )}
            </div>
          )
        )}

        {open && asking && (
          <div className="fp-agent-ask-new">
            <NewConversationAsk
              busy={earlier.starting}
              error={askError}
              onCancel={() => {
                setAsking(false);
                setAskError(null);
                composerRef.current?.focus();
              }}
              onStart={() =>
                void earlier.startNew().then((out) => {
                  if (!out.ok) return setAskError(out.error);
                  setAsking(false);
                  // Said once, in the panel's live region (the emptied panel shows it too)
                  setAnnounce(out.said);
                  composerRef.current?.focus();
                })
              }
            />
          </div>
        )}

        {open && (
          <div className="fp-agent-body">
            {!conversation.loaded && conversation.error ? (
              <div className="fp-agent-empty" role="alert">
                <p>Couldn't load the conversation.</p>
                <button type="button" className="fp-text-btn" onClick={() => void conversation.reload()}>
                  Try again
                </button>
              </div>
            ) : empty ? (
              <div className="fp-agent-empty">
                <p className="fp-agent-ask">{developer ? "What do you want validated?" : "What do you want to know?"}</p>
                <p className="fp-muted">The agent remembers this conversation.</p>
              </div>
            ) : (
              <TurnList
                turns={turns}
                now={now}
                workspaceHost={session.workspaceHost}
                runs={runs}
                hasOlder={conversation.hasOlder}
                loadingOlder={conversation.loadingOlder}
                onLoadOlder={() => void conversation.loadOlder()}
                onFocusRun={focusRun}
                onRetry={(id) => void conversation.retry(id)}
                onAction={(env, action, payload) => void onAction(env, action, payload)}
                // A retired action on an old card (#274 removed the factory ones, #269)
                onUnavailable={() => notify(UNAVAILABLE, "err")}
                renderApproval={(id) => (
                  <TurnApproval id={id} approvals={approvals} allowedHosts={allowedHosts} onDecide={decideHere} onOpenRun={focusRun} />
                )}
              />
            )}
          </div>
        )}

        {open && card && (
          <div className="fp-agent-card" onClick={(e) => (e.target as Element).closest("a") && uncover()}>
            {card}
          </div>
        )}

        <div className="fp-agent-foot">
          <AgentComposer
            ref={composerRef}
            busy={conversation.busy}
            notReadyReason={notReady}
            onSend={conversation.send}
            onType={openUp}
            prefill={prefill}
            // Chat can answer questions in the validation view; it can't validate anything itself
            placeholder={developer ? undefined : "Ask the agent…"}
          />
        </div>
        <p className="fp-visually-hidden" aria-live="polite" data-testid="agent-live">
          {announce}
        </p>
      </aside>
    </>
  );
}
