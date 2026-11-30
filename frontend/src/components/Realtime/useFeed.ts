import { useEffect, useRef, useState } from "react";
import { Chime } from "./feedback";
import { alertKind, fromSnapshot, project, type Projection } from "./projection";
import { openRealtime, type Connection, type StreamEvent } from "./stream";

export function useFeed(path: string | null) {
  const [view, setView] = useState<Projection | null>(null);
  const [connection, setConnection] = useState<Connection>("connecting");
  const [announcement, announce] = useState("");
  const [sound, setSound] = useState(false);
  const projection = useRef<Projection | null>(null);
  const chime = useRef(new Chime());

  useEffect(() => {
    setView(null);
    announce("");
    projection.current = null;
    if (!path) return;
    return openRealtime(path, {
      connection(value) {
        setConnection(value);
        if (value === "session-ended") {
          projection.current = null;
          setView(null);
          announce("");
        }
      },
      snapshot(frame) {
        const next = fromSnapshot(frame);
        projection.current = next;
        setView(next);
      },
      event(frame: StreamEvent) {
        const previous = projection.current;
        if (!previous) return;
        const next = project(previous, frame);
        if (next === previous) return;
        projection.current = next;
        setView(next);
        const kind = alertKind(next, frame);
        if (!kind) return;
        chime.current.play(kind);
        if (kind === "paid" && frame.type === "order.paid") {
          announce("New paid token #" + frame.data.token_number);
        }
        if (kind === "ready") announce("Your order is ready to collect.");
      },
    });
  }, [path]);

  useEffect(() => {
    const feedback = chime.current;
    return () => feedback.close();
  }, []);

  return {
    view, connection, announcement, sound,
    async enableSound() { setSound(await chime.current.enable()); },
  };
}
