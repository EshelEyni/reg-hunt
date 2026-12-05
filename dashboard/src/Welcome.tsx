import { useEffect, useRef } from "react";
import { BotIcon } from "./lib";

const STEPS: { title: string; real: boolean; page?: string; text: string }[] = [
  {
    title: "Real code",
    real: true,
    text:
      "We copied real code from the Linux kernel. It is the driver for NVIDIA network cards. " +
      "A driver is the program that lets a computer talk to a device. Real engineers wrote all of it.",
  },
  {
    title: "A pretend team",
    real: false,
    page: "World",
    text:
      "We made up a team of 5 developers. They are bots, not people. The robot icon marks them. " +
      "Every pretend day, they make small changes to the real code.",
  },
  {
    title: "Hidden bugs",
    real: false,
    page: "World",
    text:
      "Sometimes a bot breaks the code on purpose. We call this planting a bug. " +
      "The app writes down which change broke it. That is the answer key. The AI never sees it.",
  },
  {
    title: "Tests find the bug",
    real: false,
    page: "Inbox",
    text:
      "Pretend tests run every night. A few days after a bug is planted, a test fails. " +
      "Then a bug report shows up in the Inbox. It says what broke, but not which change did it.",
  },
  {
    title: "The AI hunts",
    real: false,
    page: "Hunts",
    text:
      "You send the AI to hunt. It reads the report and searches the code history. " +
      "Then it names the change it thinks caused the bug. Each hunt with Claude costs a few cents.",
  },
  {
    title: "We check the answer",
    real: false,
    page: "Scores",
    text:
      "We compare the AI's guess with the answer key. The Scores page shows how often it was right. " +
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

  const close = onClose;

  return (
    <dialog ref={ref} className="welcome" aria-labelledby="welcome-title" onClose={close}
      onClick={(event) => event.target === event.currentTarget && close()}>
      <div className="welcome-body">
        <h2 id="welcome-title" tabIndex={-1} autoFocus>What is this app?</h2>
        <p className="welcome-lead">
          When code breaks, someone must find the change that broke it. That takes a long time.
          This app tests an AI that does this job for you.
        </p>

        <ol className="welcome-steps">
          {STEPS.map((step, index) => (
            <li key={step.title}>
              <span className="welcome-num" aria-hidden>{index + 1}</span>
              <div>
                <div className="welcome-step-head">
                  <strong>{step.title}</strong>
                  <span className={`tag ${step.real ? "tag-real" : "tag-fake"}`}>
                    {step.real ? "real" : "made up"}
                  </span>
                  {step.page && <span className="muted small">See it on: {step.page}</span>}
                </div>
                <p>{step.text}</p>
              </div>
            </li>
          ))}
        </ol>

        <div className="welcome-box">
          <strong>About the dates</strong>
          <p>
            The pretend clock starts on the day of the last real change in our copy of the code.
            Each click on <em>Advance</em> moves it one day forward. So the dates can be in the future.
            That is fine. Those days are pretend.
          </p>
        </div>

        <div className="welcome-box">
          <strong>Real or made up?</strong>
          <p>
            The code files are real. Everything after the start date is made up: the people{" "}
            <span className="bot-name"><BotIcon /></span>, their changes, the bugs, the tests, and the reports.
          </p>
        </div>

        <div className="welcome-actions">
          <button className="primary" onClick={close}>Got it</button>
        </div>
      </div>
    </dialog>
  );
}
