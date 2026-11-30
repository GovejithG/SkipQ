import { useState } from "react";

export default function PinInput({ label }: { label: string }) {
  const [visible, setVisible] = useState(false);
  return <div className="pin-field">
    <label>{label}<input name="pin" type={visible ? "text" : "password"} inputMode="numeric"
      pattern="[0-9]{4,6}" required maxLength={6} /></label>
    <button type="button" className="button secondary" onClick={() => setVisible(!visible)}>
      {visible ? "Hide PIN" : "Show PIN"}
    </button>
  </div>;
}
