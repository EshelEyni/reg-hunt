import { useEffect, useRef } from "react";

const STEPS: { title: string; page?: string; text: string }[] = [
  {
    title: "Real code",
    text:
      "We copied real code from the Linux kernel. It is the driver for NVIDIA network cards. " +
      "A driver is the program that lets a computer talk to a device. NVIDIA engineers write it.",
  },
  {
    title: "Real bugs",
    text:
      "When an engineer fixes a bug, they write a note. The note names the change that caused the bug. " +
      "We found 1,929 of these fixes. Each note gives us the right answer.",
  },
  {
    title: "A quiz",
    page: "Bug cases",
    text:
      "For each fix, we keep the description of the bug and hide the answer. " +
      "Then we rewind the code to just before the fix. Now it is a puzzle: which change broke it?",
  },
  {
    title: "The AI hunts",
    page: "Hunts",
    text:
      "You send the AI to hunt. It reads the bug report and searches the code history, like an engineer would. " +
      "Then it names the change it thinks caused the bug. Each hunt with Claude costs a few cents.",
  },
  {
    title: "We check the answer",
    page: "Scores",
    text:
      "We compare the AI's guess with the real answer. The Scores page shows how often it was right. " +
      "It also shows two simple guessers with no AI, so we can see if the AI does better.",
  },
];

export function Welcome({ open, onClose }: { open: boolean; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  return (
    <dialog ref={ref} className="welcome" aria-labelledby="welcome-title" onClose={onClose}
      onClick={(event) => event.target === event.currentTarget && onClose()}>
      <div className="welcome-body">
        <h2 id="welcome-title" tabIndex={-1} autoFocus>What is this app?</h2>
        <p className="welcome-lead">
          When code breaks, someone must find the change that broke it. That takes a long time.
          This app tests an AI that does this job. Everything here is real data.
        </p>

        <ol className="welcome-steps">
          {STEPS.map((step, index) => (
            <li key={step.title}>
              <span className="welcome-num" aria-hidden>{index + 1}</span>
              <div>
                <div className="welcome-step-head">
                  <strong>{step.title}</strong>
                  {step.page && <span className="muted small">See it on: {step.page}</span>}
                </div>
                <p>{step.text}</p>
              </div>
            </li>
          ))}
        </ol>

        <div className="welcome-box">
          <strong>Why rewind the code?</strong>
          <p>
            If the AI could see the fix, it could just read the answer. So it only sees the code
            as it was before the fix. We call this the time fence.
          </p>
        </div>

        <div className="welcome-box">
          <strong>Practice and exam bugs</strong>
          <p>
            Every bug here is already fixed; the fix is how we know the answer. Practice bugs (dev) were
            fixed before July 2026: we tune the prompt on them, and the AI may have seen them while it
            learned. Exam bugs (test) were fixed later and are never used for tuning. They give the honest score.
          </p>
        </div>

        <div className="welcome-actions">
          <button className="primary" onClick={onClose}>Got it</button>
        </div>
      </div>
    </dialog>
  );
}
