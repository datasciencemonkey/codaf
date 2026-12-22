import type { PartyFactApi } from "../api/client";
import type { Reply } from "../api/http";
import { skillsClient, type SkillInput, type SkillsOutcome } from "../api/skills";
import type { PreferenceView, SkillAdditionView, SkillView } from "../api/views";

/**
 * The Agent sheet's writes (Floorplan spec §2.7, #223): each action is one call on the existing
 * `skills`, `preferences`, `runs` or `conversation` write module, and its outcome comes back in
 * plain words. Nothing here rejects.
 *
 * Approving an added skill is bound to what the sheet showed (#187). The approval echoes the
 * view's `bundle_sha256`, which the route checks against the stored bytes, re-validated. Before
 * sending it, the browser hashes the files it showed the same way the backend does
 * (`SkillBundle.sha256`: sha256 over every `path NUL sha256(bytes)` in path order) and sends
 * nothing if they differ. Images are not shown, so the view sends each one's sha256 (#233,
 * `SkillFile.sha256`, from the stored bytes) and the browser folds that in; a backend that sends
 * none leaves the approval on the server's hash alone, and the sheet says so.
 */

export type AgentAction =
  /** The built-in pack's one switch (#280): every built-in skill on or off at once. */
  | { type: "set_builtin_skills"; enabled: boolean }
  /** Advanced: copy the built-in skills to Unity Catalog for other tools; changes nothing here. */
  | { type: "share_builtin" }
  | { type: "save_location"; catalog: string }
  | { type: "check_skill"; input: SkillInput }
  | { type: "approve_skill"; addition: SkillAdditionView }
  | { type: "discard_skill"; addition: SkillAdditionView }
  | { type: "remove_skill"; skill: SkillView }
  | { type: "use_preference"; preference: PreferenceView }
  | { type: "remove_preference"; preference: PreferenceView }
  | { type: "set_paused"; paused: boolean }
  /** The Sandbox setting (#290, #318): a new Sandbox for each run, or prefer one of PartyFact's. */
  | { type: "set_sandbox_mode"; mode: "new_each_run" }
  | { type: "use_sandbox"; name: string }
  | { type: "create_sandbox" }
  | { type: "stop_sandbox"; name: string }
  | { type: "delete_sandbox"; name: string };

export type AgentOutcome = { ok: true; said: string } | { ok: false; error: string };

/** What the browser could prove about a review before approving it. */
export type BundleCheck =
  | { kind: "verified" }
  /** Images the sheet cannot show and has no hash for: only the server's hash binds them. */
  | { kind: "unshown"; paths: string[] }
  | { kind: "mismatch" }
  | { kind: "no_crypto" };

const UNREACHABLE = "Couldn't reach PartyFact. Try again.";
const MISMATCH = "What's shown here isn't what you'd approve. Discard it and check the skill again.";
const NO_CRYPTO = "This browser can't check the files, so the skill can't be approved here.";
const SKILL_MD = "SKILL.md";
/** The only files a bundle may carry that are not text (`bundle._IMAGE_MAGIC`). */
const IMAGE = /\.(png|jpe?g|gif)$/i;

async function digest(bytes: Uint8Array<ArrayBuffer>): Promise<Uint8Array<ArrayBuffer>> {
  return new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes));
}

const SHA256_HEX = /^[0-9a-f]{64}$/;

function hexBytes(hex: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(hex.match(/../g) ?? [], (b) => parseInt(b, 16));
}

/**
 * Hash what the sheet showed (every text file, and each image's sha256 from the view) the way
 * `SkillBundle.sha256` does, and compare with the hash the approval will carry.
 */
export async function checkShownBundle(addition: SkillAdditionView): Promise<BundleCheck> {
  const shown = new Map<string, string>([[SKILL_MD, addition.skill_md]]);
  for (const f of addition.text_files) {
    if (shown.has(f.path)) return { kind: "mismatch" };
    shown.set(f.path, f.text);
  }
  const listed = new Set(addition.files.map((f) => f.path));
  if ([...shown.keys()].some((path) => !listed.has(path))) return { kind: "mismatch" };
  const unshown = addition.files.filter((f) => !shown.has(f.path));
  // A file that is neither shown nor an image is one the owner was never shown
  if (unshown.some((f) => !IMAGE.test(f.path))) return { kind: "mismatch" };
  if (!globalThis.crypto?.subtle) return { kind: "no_crypto" };
  if (unshown.some((f) => f.sha256 !== null && !SHA256_HEX.test(f.sha256))) return { kind: "mismatch" };
  if (unshown.some((f) => f.sha256 === null)) return { kind: "unshown", paths: unshown.map((f) => f.path) };

  const enc = new TextEncoder();
  const fileHashes = new Map<string, Uint8Array<ArrayBuffer>>(unshown.map((f) => [f.path, hexBytes(f.sha256!)]));
  for (const [path, text] of shown) fileHashes.set(path, await digest(enc.encode(text)));
  const parts: Uint8Array<ArrayBuffer>[] = [];
  // Paths are ASCII (`bundle.check_path`), so code-unit order is the backend's `sorted()`
  for (const path of [...fileHashes.keys()].sort()) {
    parts.push(enc.encode(path), new Uint8Array([0]), fileHashes.get(path)!);
  }
  const all = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    all.set(p, at);
    at += p.length;
  }
  const hex = Array.from(await digest(all), (b) => b.toString(16).padStart(2, "0")).join("");
  return hex === addition.bundle_sha256 ? { kind: "verified" } : { kind: "mismatch" };
}

const fromSkills = (outcome: SkillsOutcome, said: string, fallback: string): AgentOutcome =>
  outcome.ok ? { ok: true, said } : { ok: false, error: outcome.message ?? fallback };

const fromReply = (reply: Reply<unknown>, said: string, fallback: string): AgentOutcome =>
  reply.ok ? { ok: true, said } : { ok: false, error: reply.status === 404 ? "This changed since you read it. It's up to date now." : fallback };

/**
 * A Sandbox write's refusal in the backend's own words (`api/sandboxes.py`: a run is using it,
 * sign in first, not one of yours, the cap of 3); a status line is not words, so the fallback.
 */
const fromSandboxReply = (reply: Reply<unknown>, said: string, fallback: string): AgentOutcome =>
  reply.ok
    ? { ok: true, said }
    : { ok: false, error: (reply.status === 404 || reply.status === 409) && !reply.error.startsWith("Request failed") ? reply.error : fallback };

export const NEW_CONVERSATION_SAID = "New conversation started. The last one is under Earlier conversations.";
/** Nothing said yet: the backend changes nothing, and the Floor says so instead of "started". */
export const ALREADY_FRESH = "This conversation has no messages yet, so it's already fresh.";
/** The 409 (`api/conversation.py` `REPLY_IN_FLIGHT`), in the Floor's words. */
export const STILL_REPLYING = "The agent is still replying. Start a new conversation once it has finished.";
const NEW_CONVERSATION_FAILED = "Couldn't start a new conversation. Try again.";

/**
 * `POST /api/conversation/new` (#303), from the agent panel's menu or the Agent sheet (through
 * `useEarlierConversations`, so both see it). The agent's reply still being written is a 409:
 * that one says so, in plain words. Never rejects.
 */
export async function newConversation(api: PartyFactApi, csrf: string): Promise<AgentOutcome> {
  try {
    const before = await api.views.getConversation();
    if (before.turns.length === 0 && before.in_flight_turn_id === null) return { ok: true, said: ALREADY_FRESH };
    const reply = await api.conversation.startNew(csrf);
    if (reply.ok) return { ok: true, said: NEW_CONVERSATION_SAID };
    return { ok: false, error: reply.status === 409 ? STILL_REPLYING : NEW_CONVERSATION_FAILED };
  } catch {
    return { ok: false, error: UNREACHABLE };
  }
}

/** One Agent sheet action as one write. Never rejects. */
export async function agentAct(api: PartyFactApi, csrf: string, action: AgentAction): Promise<AgentOutcome> {
  const skills = skillsClient(api.skills(() => csrf));
  try {
    switch (action.type) {
      case "set_builtin_skills": {
        const word = action.enabled ? "on" : "off";
        return fromSkills(
          await skills.setBuiltinSkills(action.enabled),
          action.enabled
            ? "Built-in skills are on. New runs and the agent in chat use them."
            : "Built-in skills are off. New runs and the agent in chat won't use them.",
          `Couldn't turn built-in skills ${word}. Try again.`
        );
      }
      case "share_builtin":
        return fromSkills(
          await skills.shareBundled(),
          "Sharing the built-in skills to Unity Catalog. It runs in the background.",
          "Couldn't share the built-in skills. Try again."
        );
      case "save_location":
        return fromSkills(await skills.saveCatalog(action.catalog.trim()), "Saved.", "Couldn't save the catalog. Try again.");
      case "check_skill":
        return fromSkills(await skills.add(action.input), "It passed the check. Review every file, then approve.", "That skill didn't pass the check.");
      case "approve_skill": {
        const check = await checkShownBundle(action.addition);
        if (check.kind === "mismatch") return { ok: false, error: MISMATCH };
        if (check.kind === "no_crypto") return { ok: false, error: NO_CRYPTO };
        const { addition_id, bundle_sha256, name } = action.addition;
        return fromSkills(
          await skills.decide({ addition_id, bundle_sha256 }, "approve"),
          `Added ${name}. It applies from the next run.`,
          "Couldn't add this skill. Try again."
        );
      }
      case "discard_skill":
        return fromSkills(
          await skills.decide({ addition_id: action.addition.addition_id }, "reject"),
          `Discarded ${action.addition.name}. Nothing was added.`,
          "Couldn't discard this skill. Try again."
        );
      case "remove_skill":
        return fromSkills(
          await skills.decide({ addition_id: action.skill.skill_id }, "remove"),
          `Removed ${action.skill.name}. Later runs won't have it.`,
          "Couldn't remove this skill. Try again."
        );
      case "use_preference":
        return fromReply(
          await api.preferences.activate(action.preference.preference_id, csrf),
          "The agent uses this from now on.",
          "Couldn't use this. Try again."
        );
      case "remove_preference":
        return fromReply(
          await api.preferences.remove(action.preference.preference_id, csrf),
          "Removed. The agent won't be told this again.",
          "Couldn't remove this. Try again."
        );
      case "set_sandbox_mode":
        return fromSandboxReply(
          await api.sandboxes.setSetting("new_each_run", null, csrf),
          "Each new run gets a new Sandbox.",
          "Couldn't change where runs go. Try again."
        );
      case "use_sandbox":
        return fromSandboxReply(
          await api.sandboxes.setSetting("reuse", action.name, csrf),
          `New runs join Sandbox ${action.name} when there's room.`,
          "Couldn't change where runs go. Try again."
        );
      case "create_sandbox":
        return fromSandboxReply(
          await api.sandboxes.create(csrf),
          "Creating a reusable Sandbox. It takes about half a minute.",
          "Couldn't create a Sandbox. Try again."
        );
      case "stop_sandbox":
        return fromSandboxReply(
          await api.sandboxes.stop(action.name, csrf),
          `Stopped ${action.name}. Its files stay; the next run starts it again.`,
          `Couldn't stop ${action.name}. Try again.`
        );
      case "delete_sandbox":
        return fromSandboxReply(
          await api.sandboxes.remove(action.name, csrf),
          `Deleted ${action.name} and its files.`,
          `Couldn't delete ${action.name}. Try again.`
        );
      case "set_paused": {
        const reply = await api.runs.setWorkerPaused(action.paused, csrf);
        const verb = action.paused ? "pause" : "resume";
        return reply.ok
          ? { ok: true, said: action.paused ? "New runs are paused." : "New runs are on again." }
          : { ok: false, error: `Couldn't ${verb} new runs. ${reply.error}` };
      }
    }
  } catch {
    return { ok: false, error: UNREACHABLE };
  }
}
