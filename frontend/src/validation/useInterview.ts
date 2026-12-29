import { useCallback, useEffect, useMemo, useRef } from "react";
import { useApi } from "../api/context";
import { CARD_CHANGED, type InterviewCard, type InterviewChoice, type PartnerType, type ValidationsApi } from "../api/validations";
import { ApiError } from "../api/views";
import { usePage } from "./page";
import { useUnsaved, whileSaving } from "./unsaved";
import { useKept, useReading } from "./useValidation";

/** What the partner typed or chose on the card (#568). Kept in this tab, so a reload or a detour loses nothing. */
export interface Typed {
  partner_name?: string;
  product_name?: string;
  description?: string;
  track?: PartnerType;
  user_agent?: string;
  /** By the first fact id of its line. */
  choices?: Readonly<Record<string, InterviewChoice>>;
  /** The fields are open, also with nothing typed in them yet. */
  open?: true;
  /** The type on the summary that they came from: "Cancel" goes back to it. */
  was?: PartnerType;
  /** The card has their changes, and they did not accept it yet. */
  pending?: true;
}

const isText = (k: string) => k !== "open" && k !== "was" && k !== "pending";
export const isTyped = (typed: Typed) => Object.keys(typed).some(isText);

function parsed(text: string): Typed {
  try {
    const found: unknown = JSON.parse(text || "{}");
    return found !== null && typeof found === "object" ? found : {};
  } catch {
    return {};
  }
}

export function useTyped() {
  const { id } = usePage();
  const key = `${id}:card`;
  const [text, keep, forget] = useKept(key, "");
  const typed = useMemo(() => parsed(text), [text]);
  const now = useRef(typed);
  now.current = typed;
  const { touch, clear } = useUnsaved(key, { kind: "describe" }, isTyped(typed) || typed.pending === true);
  const put = useCallback((next: Typed) => {
    now.current = next;
    keep(JSON.stringify(next));
    if (isTyped(next) || next.pending) touch();
  }, [keep, touch]);
  const change = useCallback((next: Typed) => put({ ...now.current, ...next }), [put]);
  const done = useCallback(() => {
    now.current = {};
    keep("");
    forget();
    clear();
  }, [keep, forget, clear]);
  return { typed, change, put, done };
}

type Body = Omit<Parameters<ValidationsApi["saveInterview"]>[1], "digest">;

/** The card as the server has it now. It is read again whenever the validation is: that is when something changed. */
export function useInterview() {
  const { id, view } = usePage();
  const { validations } = useApi();
  const fetchIt = useCallback(() => validations.getInterview(id), [validations, id]);
  const { view: card, error, read, put } = useReading(fetchIt);
  useEffect(read, [read, view]);
  const now = useRef<InterviewCard | null>(card);
  now.current = card;
  const again = useCallback(async () => {
    const next = await fetchIt();
    put(next);
    now.current = next;
    return next;
  }, [fetchIt, put]);
  /**
   * Saves on top of the card as it is now. When another tab changed it meanwhile, on top of that one: nothing counts before the
   * partner has read the card that comes back.
   */
  const save = useCallback(async (make: (card: InterviewCard) => Body) => {
    for (let tries = 1; ; tries += 1) {
      const card = now.current ?? (await again());
      try {
        const next = await whileSaving(id, validations.saveInterview(id, { digest: card.digest, ...make(card) }));
        put(next);
        now.current = next;
        return next;
      } catch (err) {
        if (!(err instanceof ApiError) || err.code !== CARD_CHANGED || tries === 3) throw err;
        await again();
      }
    }
  }, [validations, id, put, again]);
  return { card, error, read, again, save };
}
