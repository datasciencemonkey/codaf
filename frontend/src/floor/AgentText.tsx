import { revealHidden } from "./approvalText";

/** Agent-written text as text nodes, with hidden characters made visible. */
export function AgentText({ text, strict = false }: { text: string; strict?: boolean }) {
  return (
    <>
      {revealHidden(text, { strict }).map((part, i) =>
        part.hidden ? (
          <span key={i} className="fp-hidden-char" title="A character that would not show">
            {part.text}
          </span>
        ) : (
          part.text
        )
      )}
    </>
  );
}
