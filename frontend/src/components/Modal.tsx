import { useEffect, useId, useRef, type ReactNode } from "react";

export default function Modal({ title, children, onClose, className = "" }: {
  title: string; children: ReactNode; onClose: () => void; className?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && typeof dialog.showModal === "function") dialog.showModal();
    else if (dialog) dialog.setAttribute("open", "");
    return () => {
      if (dialog?.open && typeof dialog.close === "function") dialog.close();
    };
  }, []);
  return (
    <dialog ref={ref} aria-labelledby={titleId} className={"dialog " + className}
      onCancel={(event) => { event.preventDefault(); onClose(); }}>
      <div className="dialog-heading">
        <h2 id={titleId}>{title}</h2>
        <button type="button" className="button secondary" aria-label="Close dialog" onClick={onClose}>Close</button>
      </div>
      {children}
    </dialog>
  );
}
