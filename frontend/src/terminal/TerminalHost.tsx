import { useLiveSync, useSession } from "../state/useSession";
import { useTerminal } from "../state/useTerminal";
import { TerminalView } from "./TerminalView";

/**
 * The Browser Terminal's wiring, out of the retired workstation (Floorplan spec §3.4, D2; S9
 * #249): the owner's session, the terminal's state and its live refresh, around the untouched
 * `TerminalView`. The terminal is hidden, not deleted: nothing mounts this and no route or
 * palette command reaches it until the owner brings the terminal back.
 */
export function TerminalHost({ live = true }: { live?: boolean }) {
  const session = useSession({ live });
  const terminal = useTerminal(session);
  useLiveSync(session, [terminal.slice]);

  return (
    <>
      <TerminalView
        initialTabs={terminal.tabs}
        maxSessions={terminal.maxSessions}
        liveWebSocket={live}
        ugStatus={terminal.ugStatus}
        ugSettingUp={terminal.ugSettingUp}
        onSetupUg={() => void session.guard(terminal.setupUg)}
        onCreateSession={async (cmd) => {
          try {
            return await terminal.createSession(cmd);
          } catch (err) {
            session.notify(err instanceof Error ? err.message : "Action failed", "err");
            return undefined;
          }
        }}
        onCloseSession={(sid) => void session.guard(() => terminal.closeSession(sid))}
      />
      {session.notice && (
        <p role={session.notice.tone === "err" ? "alert" : "status"}>{session.notice.text}</p>
      )}
    </>
  );
}
