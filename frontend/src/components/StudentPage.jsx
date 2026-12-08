import { useState } from "react";
import { apiRequest } from "../api";

export default function StudentPage({ student = null, onSignIn, onSubmitted }) {
  const [complaintText, setComplaintText] = useState("");
  const [rollNumber, setRollNumber] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [confirmation, setConfirmation] = useState(null);

  async function handleSubmit(e) {
    e.preventDefault();
    setError("");
    setConfirmation(null);
    if (!complaintText.trim()) {
      setError("Please describe the issue before submitting.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await apiRequest("/api/complaints", {
        method: "POST",
        body: JSON.stringify({
          complaint_text: complaintText.trim(),
          roll_number: student ? null : (rollNumber.trim() || null),
        }),
      });
      setConfirmation(res);
      if (res.submitted) {
        setComplaintText("");
        setRollNumber("");
        if (onSubmitted) onSubmitted(res);
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-3xl py-2 sm:py-5">
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-9">
        <div className="max-w-2xl">
          <p className="text-sm font-medium text-slate-600">AIML Department</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-slate-900 sm:text-4xl">
            Tell us what happened
          </h1>
          <p className="mt-3 text-base leading-7 text-slate-600">
            Share a clear description so the right staff can review it.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="mt-8 space-y-5">
          <div>
            <label htmlFor="complaint" className="block text-sm font-medium text-slate-700">
              What is the issue?
            </label>
            <textarea
              id="complaint"
              rows={8}
              maxLength={2000}
              value={complaintText}
              onChange={(e) => setComplaintText(e.target.value)}
              placeholder="Describe what happened, where it happened, and who or what it affects."
              className="mt-2 w-full resize-y rounded-xl border border-slate-300 bg-white px-4 py-3 text-base leading-6 text-slate-900 placeholder:text-slate-500 focus:border-slate-500"
              aria-describedby="privacy-note"
              required
            />
            <p className="mt-2 text-right text-xs text-slate-600">{complaintText.length}/2000</p>
          </div>

          {!student && <div>
            <label htmlFor="roll" className="block text-sm font-medium text-slate-700">
              Roll number <span className="font-normal text-slate-600">(optional)</span>
            </label>
            <input
              id="roll"
              type="text"
              maxLength={24}
              value={rollNumber}
              onChange={(e) => setRollNumber(e.target.value)}
              placeholder="Leave blank to submit without it"
              className="mt-2 w-full rounded-xl border border-slate-300 bg-white px-4 py-3 text-base text-slate-900 placeholder:text-slate-500 focus:border-slate-500"
            />
          </div>}

          <p id="privacy-note" className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm leading-6 text-slate-700">
            {student
              ? `Submitting while signed in as ${student.usn}. Your complaint is linked to your account using a protected USN digest; staff do not see your USN from the report. Staff may read your words.`
              : "Your roll number is never stored as written. Don't type your name if you want to stay unnamed. Staff may read your words. Complaints flagged as serious go only to the HOD."}
          </p>

          {!student && onSignIn && <p className="text-sm text-slate-600">Want to track your complaint? <button type="button" onClick={onSignIn} className="font-semibold text-blue-700 underline underline-offset-2">Create a student account or sign in</button></p>}

          {error && (
            <div id="complaint-error" role="alert" className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900">
              {error}
            </div>
          )}

          {confirmation && (
            <div
              role="status"
              aria-live="polite"
              className={`rounded-md border px-3 py-2.5 text-sm ${
                confirmation.skipped
                  ? "border-amber-300 bg-amber-50 text-amber-900"
                  : "border-green-300 bg-green-50 text-green-900"
              }`}
            >
              {confirmation.message}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-xl bg-indigo-600 px-5 py-3 text-sm font-semibold text-white hover:bg-indigo-700 disabled:cursor-wait disabled:opacity-60 sm:w-auto"
          >
            {submitting ? "Sending complaint..." : "Send complaint"}
          </button>
        </form>
      </section>
    </div>
  );
}
