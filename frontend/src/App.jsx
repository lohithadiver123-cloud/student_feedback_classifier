import { useEffect, useState } from "react";
import { apiRequest } from "./api";
import FacultyDashboard from "./components/FacultyDashboard";
import HodDashboard from "./components/HodDashboard";
import LoginPage from "./components/LoginPage";
import StudentPage from "./components/StudentPage";
import StudentAuthPage from "./components/StudentAuthPage";
import StudentDashboard from "./components/StudentDashboard";

export default function App() {
  const [user, setUser] = useState(null);
  const [student, setStudent] = useState(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [view, setView] = useState("student");
  const [authError, setAuthError] = useState("");

  const displayName =
    user?.role === "faculty"
      ? user.entities?.find((entity) => entity?.trim()) || user.username
      : user?.username;
  const displayRole =
    user?.role === "hod"
      ? "HOD"
      : user?.role === "faculty"
        ? `Faculty${user.roles?.length ? ` · ${user.roles.map((role) => role === "erp" ? "ERP" : role.charAt(0).toUpperCase() + role.slice(1)).join(", ")} coordinator${user.roles.length > 1 ? "s" : ""}` : ""}`
        : "";

  useEffect(() => {
    Promise.all([
      apiRequest("/api/auth/me").then((value) => ({ ok: true, value })).catch((error) => ({ ok: false, error })),
      apiRequest("/api/student/auth/me").then((value) => ({ ok: true, value })).catch((error) => ({ ok: false, error })),
    ]).then(([staffAuth, studentAuth]) => {
      if (staffAuth.ok) {
        setUser(staffAuth.value.user);
        setView("dashboard");
      } else if (studentAuth.ok) {
        setStudent(studentAuth.value.student);
        setView("student-dashboard");
      } else if (staffAuth.error.status !== 401 || studentAuth.error.status !== 401) {
        setAuthError("Sign-in could not be checked. You can still submit a complaint or try again later.");
      }
    }).finally(() => setCheckingAuth(false));
  }, []);

  async function handleLogout() {
    try {
      await apiRequest("/api/auth/logout", { method: "POST" });
    } catch {
      // Clear local state regardless
    }
    setUser(null);
    setView("student");
  }

  async function handleStudentLogout() {
    try {
      await apiRequest("/api/student/auth/logout", { method: "POST" });
    } catch {
      // Clear local state regardless
    }
    setStudent(null);
    setView("student");
  }

  return (
    <div className="min-h-screen bg-[#F5F7FA] text-slate-900">
      <header className="relative z-10 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-screen-2xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
          <button
            onClick={() => setView(user ? "dashboard" : student ? "student-dashboard" : "student")}
            className="flex items-center gap-2.5 text-left text-base font-semibold tracking-tight text-slate-900"
          >
            <span aria-hidden="true" className="grid size-8 place-items-center rounded-lg bg-blue-700 text-sm font-bold text-white">A</span>
            <span><span className="block">AIML Grievance Portal</span><span className="mt-0.5 block text-xs font-normal text-slate-500">Department of Artificial Intelligence &amp; ML</span></span>
          </button>

          <nav aria-label="Main navigation" className="flex flex-wrap items-center gap-2 text-sm">
            {!student && <button
              onClick={() => setView("student")}
              aria-current={view === "student" ? "page" : undefined}
              className={`rounded-md px-3 py-1.5 font-medium ${
                view === "student"
                  ? "border-b-2 border-indigo-600 text-indigo-700"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Submit Complaint
            </button>}

            {user ? (
              <>
                <span className="flex flex-col border-l border-slate-200 pl-3 leading-tight">
                  <span className="font-semibold text-slate-900">{displayName}</span>
                  <span className="mt-1 text-xs text-slate-600">{displayRole}</span>
                </span>
                <button
                  onClick={() => setView("dashboard")}
                  aria-current={view === "dashboard" ? "page" : undefined}
                  className={`rounded-md px-3 py-1.5 font-medium ${
                    view === "dashboard"
                      ? "border-b-2 border-indigo-600 text-indigo-700"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Dashboard
                </button>
                <button
                  onClick={handleLogout}
                  className="rounded-md border border-slate-300 px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50"
                >
                  Sign Out
                </button>
              </>
            ) : student ? (
              <>
                <span className="border-l border-slate-200 pl-3 font-semibold text-slate-800">{student.usn}</span>
                <button onClick={() => setView("student-dashboard")} aria-current={view === "student-dashboard" || view === "student" ? "page" : undefined} className={`rounded-md px-3 py-1.5 font-medium ${view === "student-dashboard" || view === "student" ? "border-b-2 border-blue-600 text-blue-700" : "text-slate-600 hover:text-slate-900"}`}>My Portal</button>
                <button onClick={handleStudentLogout} className="rounded-md border border-slate-300 px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50">Sign Out</button>
              </>
            ) : (
              <>
                <button onClick={() => setView("student-auth")} aria-current={view === "student-auth" ? "page" : undefined} className="rounded-md px-3 py-1.5 font-medium text-slate-600 hover:text-slate-900">Student Sign In</button>
                <button onClick={() => setView("login")} aria-current={view === "login" ? "page" : undefined} className={`rounded-md px-3 py-1.5 font-medium ${view === "login" ? "border-b-2 border-indigo-600 text-indigo-700" : "text-slate-600 hover:text-slate-900"}`}>Staff Login</button>
              </>
            )}
          </nav>
        </div>
      </header>

      {authError && (
        <div role="alert" className="mx-auto mt-4 max-w-6xl px-4 sm:px-6">
          <p className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            {authError}
          </p>
        </div>
      )}

      <main className="mx-auto max-w-screen-2xl px-4 py-6 sm:px-6 lg:px-8 lg:py-8">
        {checkingAuth ? (
          <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
            Checking sign-in...
          </div>
        ) : view === "student" && student ? (
          <StudentDashboard student={student} />
        ) : view === "student" ? (
          <StudentPage student={student} onSignIn={!student ? () => setView("student-auth") : undefined} />
        ) : view === "student-auth" && !student ? (
          <StudentAuthPage onAuthSuccess={(profile) => { setStudent(profile); setView("student-dashboard"); setAuthError(""); }} />
        ) : view === "student-dashboard" && student ? (
          <StudentDashboard student={student} />
        ) : view === "login" && !user ? (
          <LoginPage
            onLoginSuccess={(loggedInUser) => {
              setUser(loggedInUser);
              setAuthError("");
              setView("dashboard");
            }}
          />
        ) : user?.role === "hod" ? (
          <HodDashboard />
        ) : user?.role === "faculty" ? (
          <FacultyDashboard user={user} />
        ) : (
          <StudentPage />
        )}
      </main>
    </div>
  );
}
