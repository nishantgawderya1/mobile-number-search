import { useEffect, useRef, useState } from "react";
import { ApiError, createSession, holdNumber, type Hold, type Match } from "./api";

const namespace = "number-search:";
const holdWindow = 300_000;

function read<T>(key: string, fallback: T): T {
  try {
    const value = sessionStorage.getItem(namespace + key);
    return value ? JSON.parse(value) as T : fallback;
  } catch {
    return fallback;
  }
}

function write<T>(key: string, value: T) {
  try {
    sessionStorage.setItem(namespace + key, JSON.stringify(value));
  } catch {
    // The current tab can still complete the hold without persisted storage.
  }
}

function isActive(hold: Hold, now: number) {
  return Date.parse(hold.expires_at) > now;
}

type Attempt = { key: string; started: number };
type Notice = { text: string; type: "success" | "error" | "info" };

export function useHolds(refresh: () => void) {
  const [holds, setHolds] = useState(() => read<Hold[]>("holds", []).filter((hold) => isActive(hold, Date.now())));
  const [now, setNow] = useState(Date.now);
  const [pending, setPending] = useState<number | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const token = useRef(read<string | null>("token", null));
  const attempts = useRef(read<Record<number, Attempt>>("attempts", {}));
  const inProgress = useRef(false);

  useEffect(() => {
    if (!holds.length) return;
    const update = () => setNow(Date.now());
    const timer = window.setInterval(update, 500);
    window.addEventListener("focus", update);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", update);
    };
  }, [holds.length]);

  useEffect(() => {
    const active = holds.filter((hold) => isActive(hold, now));
    if (active.length !== holds.length) {
      write("holds", active);
      setHolds(active);
      setNotice({ text: "A hold expired. The number can appear in searches again.", type: "info" });
      refresh();
    }
  }, [holds, now, refresh]);

  async function placeHold(match: Match) {
    if (inProgress.current) return;
    inProgress.current = true;
    setPending(match.id);
    setNotice(null);

    const started = Date.now();
    const saved = attempts.current[match.id];
    const attempt = saved && started - saved.started < holdWindow
      ? saved : { key: Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
        byte.toString(16).padStart(2, "0")).join(""), started };
    attempts.current = Object.fromEntries(
      Object.entries(attempts.current).filter(([, value]) => started - value.started < holdWindow),
    );
    attempts.current[match.id] = attempt;
    write("attempts", attempts.current);

    function clearAttempt() {
      delete attempts.current[match.id];
      write("attempts", attempts.current);
    }

    try {
      if (!token.current) {
        token.current = (await createSession()).token;
        write("token", token.current);
      }
      const hold = await holdNumber(match.id, token.current, attempt.key);
      clearAttempt();
      const next = [hold, ...holds.filter((item) => item.id !== hold.id && isActive(item, Date.now()))];
      write("holds", next);
      setNow(Date.now());
      setHolds(next);
      setNotice({ text: `${match.number} is on hold for you.`, type: "success" });
      refresh();
    } catch (error) {
      if (error instanceof ApiError && (error.status === 409 || error.status === 404)) {
        clearAttempt();
        setNotice({ text: `${match.number} is no longer available. Choose another number.`, type: "error" });
        refresh();
      } else {
        setNotice({ text: "We couldn’t confirm the hold. Try holding the same number again.", type: "error" });
      }
    } finally {
      setPending(null);
      inProgress.current = false;
    }
  }

  return { holds: holds.filter((hold) => isActive(hold, now)), now, pending, notice, placeHold };
}

export function countdown(expiresAt: string, now: number) {
  const seconds = Math.max(0, Math.ceil((Date.parse(expiresAt) - now) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
