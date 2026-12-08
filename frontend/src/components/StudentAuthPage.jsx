import { useState } from "react";
import { apiRequest } from "../api";

export default function StudentAuthPage({ onAuthSuccess }) {
  const [mode, setMode] = useState("login");
  const [usn, setUsn] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const registering = mode === "register";

  async function handleSubmit(event) {
    event.preventDefault();
    setError("");
    setLoading(true);
    try {
      const response = await apiRequest(`/api/student/auth/${registering ? "register" : "login"}`, {
        method: "POST",
        body: JSON.stringify({ usn: usn.trim().toUpperCase(), password }),
      });
      onAuthSuccess(response.student);
    } catch (err) {
      setError(err.message || "Student sign-in failed.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="mx-auto max-w-md py-3 sm:py-8">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
        <p className="text-sm font-medium text-blue-700">Student access</p>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-slate-900">{registering ? "Create your account" : "Sign in to track complaints"}</h1>
        <p className="mt-2 text-sm leading-6 text-slate-600">Use your USN and password to submit complaints and follow their status.</p>

        <div className="mt-5 grid grid-cols-2 rounded-lg bg-slate-100 p-1" aria-label="Student account options">
          {[{ id: "login", label: "Sign in" }, { id: "register", label: "Create account" }].map((option) => (
            <button key={option.id} type="button" onClick={() => { setMode(option.id); setError(""); }} aria-pressed={mode === option.id} className={`rounded-md px-3 py-2 text-sm font-medium ${mode === option.id ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"}`}>
              {option.label}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4">
          <div>
            <label htmlFor="student-usn" className="block text-sm font-medium text-slate-700">University seat number (USN)</label>
            <input id="student-usn" type="text" required maxLength={10} autoCapitalize="characters" autoComplete="username" placeholder="1AY24AI063" value={usn} onChange={(event) => setUsn(event.target.value.toUpperCase())} className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm uppercase text-slate-900 placeholder:normal-case placeholder:text-slate-400 focus:border-blue-600" />
            <p className="mt-1.5 text-xs text-slate-500">Example: 1AY24AI063</p>
          </div>
          <div>
            <label htmlFor="student-password" className="block text-sm font-medium text-slate-700">Password</label>
            <input id="student-password" type="password" required minLength={registering ? 8 : 1} maxLength={128} autoComplete={registering ? "new-password" : "current-password"} value={password} onChange={(event) => setPassword(event.target.value)} className="mt-2 w-full rounded-lg border border-slate-300 px-3 py-2.5 text-sm text-slate-900 focus:border-blue-600" />
            {registering && <p className="mt-1.5 text-xs text-slate-500">Use at least 8 characters.</p>}
          </div>
          {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">{error}</p>}
          <button type="submit" disabled={loading} className="w-full rounded-lg bg-blue-700 px-4 py-2.5 text-sm font-semibold text-white hover:bg-blue-800 disabled:cursor-wait disabled:opacity-60">
            {loading ? "Please wait..." : registering ? "Create account" : "Sign in"}
          </button>
        </form>
        {registering && <p className="mt-4 border-t border-slate-100 pt-4 text-xs leading-5 text-slate-500">This demo checks the USN format but does not verify it against college records. Complaints you submit after creating your account will appear in your tracking page.</p>}
      </section>
    </div>
  );
}
