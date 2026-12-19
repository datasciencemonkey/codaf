import { PAGE_HASH, WORKSTATION_HASH } from "./routes";
import { isTrack, trackInfo, type Track } from "./tracks";

/**
 * The owner's request as it moves Home → Launch → workstation Chat (design spec §6.2, §7.4).
 *
 * Home, Launch and the workstation are never mounted together (Root swaps them on the hash), so
 * the request is parked outside React while the next page mounts. Nothing goes in the URL.
 *
 * - Home → Launch: a draft in sessionStorage (`pf-launch-draft`, JSON `{text, track}`; a bare
 *   `{text}` opens on Connected ISV), so the typed text survives a reload of #launch
 *   (the owner leaves for Databricks to approve the sign-in). It is request text, never a
 *   credential.
 * - Launch → Chat: module memory only, taken once by the workstation and sent through its
 *   existing chat submit path. A reload drops it, so a turn is never sent twice.
 */
export interface LaunchRequest {
  text: string;
  track: Track | null;
}

const DRAFT_KEY = "pf-launch-draft";

export function readLaunchDraft(): LaunchRequest | null {
  try {
    const raw = window.sessionStorage.getItem(DRAFT_KEY);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    const draft = parsed as Record<string, unknown>;
    const text = typeof draft.text === "string" ? draft.text : "";
    // A draft without a track (a plain {text}) opens on the default chip; null is "Not sure yet"
    if (!("track" in draft)) return { text, track: "connected_isv" };
    return { text, track: isTrack(draft.track) ? draft.track : null };
  } catch {
    return null;
  }
}

export function saveLaunchDraft(request: LaunchRequest): void {
  try {
    window.sessionStorage.setItem(DRAFT_KEY, JSON.stringify(request));
  } catch {
    // Storage unavailable: Launch still opens, with an empty field
  }
}

export function clearLaunchDraft(): void {
  try {
    window.sessionStorage.removeItem(DRAFT_KEY);
  } catch {
    // Storage unavailable
  }
}

/** Home's vertex button and Enter in its field (§6.2): carry the request to Launch. */
export function goToLaunch(request: LaunchRequest): void {
  saveLaunchDraft(request);
  window.location.hash = PAGE_HASH.launch;
}

let pendingChat: LaunchRequest | null = null;

/** Launch's submit (§7.4): park the request for the workstation and open Chat. */
export function handOffToChat(request: LaunchRequest): void {
  pendingChat = { text: request.text, track: request.track };
  clearLaunchDraft();
  window.location.hash = WORKSTATION_HASH;
}

/** The request waiting for the workstation, without taking it (safe in a state initializer). */
export function peekChatHandoff(): LaunchRequest | null {
  return pendingChat;
}

/** Take the waiting request; a second call returns null, so it is sent once. */
export function takeChatHandoff(): LaunchRequest | null {
  const request = pendingChat;
  pendingChat = null;
  return request;
}

/** The text the agent sees: the track as a leading line, then the request (§7.4). */
export function launchPrompt(request: LaunchRequest): string {
  const text = request.text.trim();
  const track = trackInfo(request.track);
  return track ? `Track: ${track.label}\n${text}` : text;
}
