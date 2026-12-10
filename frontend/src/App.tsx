import React, { Suspense, lazy, useEffect, useState } from "react";
import { api, ApiProblemError, authSession, tryRefreshSession, type AuthUser } from "./api/client";
import { HelpSopModal } from "./components/HelpSopModal";
import { SessionTimeoutModal } from "./components/SessionTimeoutModal";
import { offlineQueue } from "./crypto/offlineQueue";
import { TRANSLATIONS, type Lang } from "./i18n/translations";

const FrontlinePage = lazy(() => import("./pages/FrontlinePage"));
const CommandCenterPage = lazy(() => import("./pages/CommandCenterPage"));
const WorkbenchPage = lazy(() => import("./pages/WorkbenchPage"));

type TabId = "frontline" | "command" | "workbench";

const DEMO_ACCOUNTS = [
  "approver_reg",
  "manager_b",
  "pharmacist_b",
  "pharmacist_a",
  "auditor_1"
] as const;

export const App: React.FC = () => {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [username, setUsername] = useState("approver_reg");
  const [password, setPassword] = useState("");
  const [signingIn, setSigningIn] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);

  const [lang, setLang] = useState<Lang>("en");
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [tab, setTab] = useState<TabId>("command");
  const [liveMessage, setLiveMessage] = useState("");
  const [helpOpen, setHelpOpen] = useState(false);
  const [sessionWarnOpen, setSessionWarnOpen] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(120);

  const t = TRANSLATIONS[lang];

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

  useEffect(() => {
    if (!user) return;
    const timer = window.setInterval(() => {
      const remSec = Math.max(0, Math.floor((authSession.expiresAtMs - Date.now()) / 1000));
      if (remSec > 0 && remSec <= 120) {
        setSecondsLeft(remSec);
        setSessionWarnOpen(true);
      }
    }, 15000);
    return () => window.clearInterval(timer);
  }, [user]);

  const announce = (msg: string) => {
    setLiveMessage(msg);
  };

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoginError(null);
    setSigningIn(true);
    try {
      const loggedUser = await api.login(username, password);
      await offlineQueue.initializeOrUnlock(password).catch(() => {});
      setUser(loggedUser);
      setPassword("");
      setTab(loggedUser.role === "PHARMACIST" ? "frontline" : "command");
      announce(`Signed in as ${loggedUser.username} (${loggedUser.role}).`);
    } catch (err) {
      const msg =
        err instanceof ApiProblemError ? err.message : "Unable to sign in. Check credentials.";
      setLoginError(msg);
    } finally {
      setSigningIn(false);
    }
  };

  return (
    <>
      <a href="#main-content" className="skip-link">
        {t.skipToContent}
      </a>

      <header className="app-header">
        <div className="brand-mark">
          <span className="brand-icon" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3">
              <path d="M3 12h4l3-7 4 14 3-7h4" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>
          <strong style={{ fontSize: "1.15rem", letterSpacing: "-0.01em" }}>{t.appTitle}</strong>
          {user && (
            <span className="user-pill">
              {user.username} &middot; {user.role}
            </span>
          )}
        </div>

        <div className="header-controls">
          <button
            type="button"
            onClick={() => setLang((prev) => (prev === "en" ? "hi" : "en"))}
            aria-label="Switch language between English and Hindi"
          >
            {lang === "en" ? "हिन्दी (HI)" : "English (EN)"}
          </button>
          <button
            type="button"
            onClick={() => setTheme((prev) => (prev === "light" ? "dark" : "light"))}
          >
            {theme === "light" ? t.themeDark : t.themeLight}
          </button>
          <button type="button" onClick={() => setHelpOpen(true)}>
            {t.helpSop}
          </button>
          {user && (
            <button
              type="button"
              onClick={async () => {
                await api.logout();
                offlineQueue.lock();
                setUser(null);
                announce("Signed out.");
              }}
            >
              {t.logout}
            </button>
          )}
        </div>
      </header>

      <div aria-live="polite" className="sr-only">
        {liveMessage}
      </div>

      <main id="main-content" tabIndex={-1}>
        {!user ? (
          <section className="card login-shell" aria-labelledby="login-heading">
            <div>
              <h1 id="login-heading" style={{ margin: "0 0 0.35rem", fontSize: "1.55rem" }}>
                {t.appTitle} Sign In
              </h1>
              <p style={{ color: "var(--text-secondary)", margin: 0, fontSize: "0.92rem" }}>
                Simulated demonstration environment (zero patient PHI/PII). Select a demo role:
              </p>
            </div>
            <div className="demo-chip-row" role="group" aria-label="Demo accounts">
              {DEMO_ACCOUNTS.map((acct) => (
                <button
                  key={acct}
                  type="button"
                  className="demo-chip"
                  aria-pressed={username === acct}
                  onClick={() => setUsername(acct)}
                >
                  {acct}
                </button>
              ))}
            </div>
            <form onSubmit={handleLogin} style={{ display: "grid", gap: "0.85rem" }} noValidate>
              <div>
                <label htmlFor="login-user" style={{ fontWeight: 600 }}>
                  Username
                </label>
                <br />
                <input
                  id="login-user"
                  name="username"
                  autoComplete="username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  aria-invalid={loginError ? "true" : "false"}
                  aria-describedby={loginError ? "login-err" : undefined}
                  required
                  style={{ width: "100%", marginTop: "0.25rem" }}
                />
              </div>
              <div>
                <label htmlFor="login-pass" style={{ fontWeight: 600 }}>
                  Password
                </label>
                <br />
                <input
                  id="login-pass"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  aria-invalid={loginError ? "true" : "false"}
                  aria-describedby={loginError ? "login-err" : undefined}
                  required
                  style={{ width: "100%", marginTop: "0.25rem" }}
                />
              </div>
              {loginError && (
                <p id="login-err" role="alert" className="alert-banner">
                  {loginError}
                </p>
              )}
              <button type="submit" className="primary" disabled={signingIn}>
                {signingIn ? "Signing In..." : "Sign In"}
              </button>
            </form>
          </section>
        ) : (
          <>
            <nav aria-label="Role workspaces" className="workspace-tabs">
              <button
                type="button"
                className={tab === "command" ? "primary" : ""}
                aria-current={tab === "command" ? "page" : undefined}
                onClick={() => setTab("command")}
              >
                {t.navCommand}
              </button>
              <button
                type="button"
                className={tab === "workbench" ? "primary" : ""}
                aria-current={tab === "workbench" ? "page" : undefined}
                onClick={() => setTab("workbench")}
              >
                {t.navWorkbench}
              </button>
              <button
                type="button"
                className={tab === "frontline" ? "primary" : ""}
                aria-current={tab === "frontline" ? "page" : undefined}
                onClick={() => setTab("frontline")}
              >
                {t.navFrontline}
              </button>
            </nav>

            <h1 style={{ fontSize: "1.45rem", marginTop: 0 }}>
              {tab === "command"
                ? t.navCommand
                : tab === "workbench"
                  ? t.navWorkbench
                  : t.navFrontline}
            </h1>

            <Suspense fallback={<div className="card">Loading workspace...</div>}>
              {tab === "command" && (
                <CommandCenterPage user={user} lang={lang} t={t} announce={announce} />
              )}
              {tab === "workbench" && (
                <WorkbenchPage user={user} lang={lang} t={t} announce={announce} />
              )}
              {tab === "frontline" && (
                <FrontlinePage user={user} lang={lang} t={t} announce={announce} />
              )}
            </Suspense>
          </>
        )}
      </main>

      <HelpSopModal open={helpOpen} onClose={() => setHelpOpen(false)} />
      <SessionTimeoutModal
        open={sessionWarnOpen}
        secondsLeft={secondsLeft}
        onExtend={async () => {
          await tryRefreshSession();
          setSessionWarnOpen(false);
          announce("Session extended.");
        }}
        onDismiss={() => setSessionWarnOpen(false)}
        t={t}
      />
    </>
  );
};

export default App;
