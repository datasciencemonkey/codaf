import { useState } from "react";
import { useApi } from "../api/context";
import { usePage } from "./page";
import { Copy, Outcome } from "./parts";
import { useDoing } from "./useValidation";
import { nameText } from "./words";

/** As the server names the download, whatever the product is called. */
const FILE = "validation-package.zip";

/** Hands the file to the browser, which asks or saves as it always does. */
function save(file: Blob) {
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = FILE;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000); // the browser still reads from it
}

/**
 * After a send (#438): the package is in the partner's own outbox, where Databricks cannot open it, and nothing tells
 * Databricks. So the partner downloads it and hands it over (#515), with a message that has its fingerprint. PartyFact cannot
 * know if they did: "I told them" is their own word (#511), and a receipt can take its place later (#381).
 */
export function HandOver({ sha256 }: { sha256: string | null }) {
  const { id, view, write } = usePage();
  const { validations } = useApi();
  const { busy, error, run } = useDoing();
  const getting = useDoing();
  const [has, setHas] = useState(false);
  const told = view.told_databricks_at !== null;
  const message = [
    `Our validation package for ${nameText(view.product_name)} is ready for Databricks to review. The file is ${FILE}.`,
    ...(sha256
      ? [
          `Its fingerprint (SHA-256): ${sha256}`,
          `To check that the file is unchanged, run this where you saved it. It must give the same fingerprint:\nshasum -a 256 ${FILE}`,
          `On Windows, in PowerShell (it prints capital letters):\nGet-FileHash ${FILE}`,
          `If it is not found, your browser may have unpacked or renamed it. Save it again as ${FILE}.`,
        ]
      : []),
  ].join("\n\n");
  return (
    <>
      {sha256 && (
        <button
          type="button"
          className={!told && !has ? "fp-next-action fp-val-go" : "fp-val-quiet fp-val-start"}
          disabled={getting.busy}
          aria-busy={getting.busy || undefined}
          onClick={() => void getting.run(() => validations.downloadPackage(id, sha256).then(save)).then(setHas)}
        >
          {getting.busy ? "Downloading…" : "Download the package"}
        </button>
      )}
      <Outcome error={getting.error} />
      {/* The file was not at fault, as far as anybody knows, so there is another way to it */}
      {getting.error && (getting.error.status === 0 || getting.error.status >= 500) && view.package_path && (
        <p className="fp-val-note">
          You can also take it from your outbox yourself: its path is under “What is in your package”. Save it as {FILE}, and check it with
          the command in the message.
        </p>
      )}
      <div className="fp-val-code">
        <p className="fp-val-code-title">A message to send with it</p>
        <div className="fp-val-message" tabIndex={0} role="group" aria-label="A message to send with it">{message}</div>
      </div>
      <div className="fp-val-row fp-val-actions">
        <Copy text={message} label="Copy the message" primary={!told && (has || !sha256)} />
        {/* Not before the page has heard of the send: until then there is nothing to say it about */}
        {view.sent_at !== null && (
          <button type="button" className="fp-val-quiet" disabled={busy} onClick={() => void run(() => write((api, id) => api.setTold(id, view.cycle_number, !told)))}>{told ? "I have not told them yet" : "I told them"}</button>
        )}
      </div>
      <Outcome error={error} />
    </>
  );
}
