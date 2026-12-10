import React, { Suspense, lazy, useCallback, useEffect, useState } from "react";
import { api, ApiProblemError, authSession, tryRefreshSession, type AuthUser } from "./api/client";
import { CapsuleSplash } from "./components/CapsuleSplash";
import { DocsModal } from "./components/DocsModal";
import { HelpSopModal } from "./components/HelpSopModal";
import { Icon } from "./components/Icon";
import { SessionTimeoutModal } from "./components/SessionTimeoutModal";
import { SiteFooter } from "./components/SiteFooter";
import { offlineQueue } from "./crypto/offlineQueue";
import { TRANSLATIONS, type Lang } from "./i18n/translations";

const FrontlinePage = lazy(() => import("./pages/FrontlinePage"));
const CommandCenterPage = lazy(() => import("./pages/CommandCenterPage"));
const WorkbenchPage = lazy(() => import("./pages/WorkbenchPage"));

type TabId = "frontline" | "command" | "workbench";

const DEMO_ACCOUNTS = [
  { username: "approver_reg", title: "Regional approver", desc: "Approval authority" },
  { username: "manager_b", title: "Facility manager", desc: "CHC Shivpuri" },
  { username: "pharmacist_b", title: "Pharmacist", desc: "CHC Shivpuri" },
  { username: "pharmacist_a", title: "Pharmacist", desc: "PHC Rampur" },
  { username: "auditor_1", title: "Auditor", desc: "Read-only oversight" }
] as const;

const TAB_META: Record<
  TabId,
  { labelKey: "navCommand" | "navWorkbench" | "navFrontline"; desc: string }
> = {
  command: {
    labelKey: "navCommand",
    desc: "District-wide supply risk, redistribution proposals and procurement recommendations."
  },
  workbench: {
    labelKey: "navWorkbench",
    desc: "Review, approve and stress-test transfer decisions with full governance controls."
  },
  frontline: {
    labelKey: "navFrontline",
    desc: "Record stock movements, confirm physical batches and receive shipments."
  }
};

const TAB_ORDER: TabId[] = ["command", "workbench", "frontline"];

const roleLabel = (role: string): string =>
  role
    .replaceAll("_", " ")
    .toLowerCase()
    .replace(/\b\w/g, (letter) => letter.toUpperCase());

const WorkspaceIcon: React.FC<{ tab: TabId }> = ({ tab }) => {
  if (tab === "command") return <Icon name="command" size={18} />;
  if (tab === "workbench") return <Icon name="approvals" size={18} />;
  return <Icon name="frontline" size={18} />;
};

const LoginScreen: React.FC<{
  t: (typeof TRANSLATIONS)["en"];
  lang: Lang;
  theme: "light" | "dark";
  username: string;
  password: string;
  signingIn: boolean;
  loginError: string | null;
  onUsername: (value: string) => void;
  onPassword: (value: string) => void;
  onSubmit: (event: React.FormEvent) => void;
  onToggleLang: () => void;
  onToggleTheme: () => void;
  onHelp: () => void;
  onDocs: () => void;
  onReplayIntro: () => void;
  splashOpen: boolean;
  onSplashDone: () => void;
}> = ({
  t,
  lang,
  theme,
  username,
  password,
  signingIn,
  loginError,
  onUsername,
  onPassword,
  onSubmit,
  onToggleLang,
  onToggleTheme,
  onHelp,
  onDocs,
  onReplayIntro,
  splashOpen,
  onSplashDone
}) => (
  <>
    <a href="#main-content" className="skip-link">
      {t.skipToContent}
    </a>
    <CapsuleSplash open={splashOpen} onDone={onSplashDone} />

    <div className="login-controls">
      <button
        type="button"
        onClick={onToggleLang}
        aria-label="Switch language between English and Hindi"
      >
        <Icon name="globe" size={16} />
        {lang === "en" ? "हिन्दी" : "English"}
      </button>
      <button type="button" onClick={onToggleTheme} aria-label={theme === "light" ? t.themeDark : t.themeLight}>
        <Icon name={theme === "light" ? "moon" : "sun"} size={16} />
        {theme === "light" ? t.themeDark : t.themeLight}
      </button>
      <button type="button" onClick={onDocs}>
        <Icon name="book" size={16} />
        Docs
      </button>
      <button type="button" onClick={onHelp} aria-label={t.helpSop}>
        <Icon name="help" size={16} />
        {t.helpSop}
      </button>
    </div>

    <div className="login-shell-wrap">
      <div className="login-page">
        <section className="login-brand" aria-label="About AushadhiPulse">
          <div className="brand">
            <span className="brand-logo" aria-hidden="true">
              <Icon name="activity" size={21} strokeWidth={2.2} />
            </span>
            <span>
              <span className="brand-name">AushadhiPulse</span>
              <span className="brand-tagline">An Intelligent Supply System</span>
            </span>
          </div>

          <div className="login-hero">
            <h1>
              Medicine supply,
              <br />
              ahead of the shortage.
            </h1>
            <p>
              An intelligent medicine supply system that forecasts stockouts, rescues expiring
              batches and optimizes facility transfers — with every recommendation explained,
              approved by a human and recorded in an immutable audit trail.
            </p>
          </div>

          <div className="login-points">
            <div className="login-point">
              <span className="login-point-icon" aria-hidden="true">
                <Icon name="shield" size={16} />
              </span>
              <div>
                <strong>Human-in-the-loop governance</strong>
                <span>Step-up approval, segregation of duties and break-glass oversight.</span>
              </div>
            </div>
            <div className="login-point">
              <span className="login-point-icon" aria-hidden="true">
                <Icon name="lock" size={16} />
              </span>
              <div>
                <strong>Zero patient PHI / PII</strong>
                <span>Simulated demonstration data only, protected by AES-256-GCM offline queues.</span>
              </div>
            </div>
            <div className="login-point">
              <span className="login-point-icon" aria-hidden="true">
                <Icon name="database" size={16} />
              </span>
              <div>
                <strong>Grounded, auditable decisions</strong>
                <span>Every proposal carries its numbers, evidence and verification trail.</span>
              </div>
            </div>
          </div>

          <div className="login-brand-meta">
            <p className="login-brand-foot">
              Made by <strong>Nakul</strong> · AushadhiPulse — An Intelligent Supply System ·
              Synthetic data only
            </p>
            <div className="login-brand-links">
              <button type="button" className="brand-chip-link" onClick={onDocs}>
                <Icon name="book" size={14} />
                Architecture &amp; Docs
              </button>
              <a
                href="https://github.com/nakulcodebase/AushadhiPulse"
                target="_blank"
                rel="noopener noreferrer"
                className="brand-chip-link"
              >
                <Icon name="github" size={14} />
                GitHub Repo
                <Icon name="external-link" size={12} />
              </a>
            </div>
          </div>
        </section>

        <main id="main-content" className="login-form-wrap" tabIndex={-1}>
          <div className="login-card">
            <h1>Sign in</h1>
            <p className="login-sub">
              Choose a demo role to explore the district supply workflow. No real patient data
              is used.
            </p>

            <div className="demo-roles" role="group" aria-label="Demo accounts">
              {DEMO_ACCOUNTS.map((account) => (
                <button
                  key={account.username}
                  type="button"
                  className="demo-role"
                  aria-pressed={username === account.username}
                  onClick={() => onUsername(account.username)}
                >
                  <span className="role-name">{account.title}</span>
                  <span className="role-desc">
                    {account.username} · {account.desc}
                  </span>
                </button>
              ))}
            </div>

            <form onSubmit={onSubmit} className="login-form" noValidate>
              <div className="field">
                <label htmlFor="login-user">Username</label>
                <input
                  id="login-user"
                  name="username"
                  autoComplete="username"
                  value={username}
                  onChange={(event) => onUsername(event.target.value)}
                  aria-invalid={loginError ? "true" : "false"}
                  aria-describedby={loginError ? "login-err" : undefined}
                  required
                />
              </div>
              <div className="field">
                <label htmlFor="login-pass">Password</label>
                <input
                  id="login-pass"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => onPassword(event.target.value)}
                  aria-invalid={loginError ? "true" : "false"}
                  aria-describedby={loginError ? "login-err" : undefined}
                  required
                />
              </div>
              {loginError && (
                <p id="login-err" role="alert" className="alert-banner">
                  {loginError}
                </p>
              )}
              <button type="submit" className="primary frontline-action" disabled={signingIn}>
                {signingIn ? "Signing in…" : "Sign in"}
              </button>
            </form>

            <p className="login-hint">
              Demo password: <code>DemoPass#2026</code> · Simulated data, safe to explore.
            </p>
          </div>
        </main>
      </div>

      <SiteFooter
        onOpenDocs={onDocs}
        onOpenHelp={onHelp}
        onReplayIntro={onReplayIntro}
      />
    </div>
  </>
);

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
  const [docsOpen, setDocsOpen] = useState(false);
  const [splashOpen, setSplashOpen] = useState(true);
  const [sessionWarnOpen, setSessionWarnOpen] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(120);

  const t = TRANSLATIONS[lang];
  const activeMeta = TAB_META[tab];
  const activeTitle = t[activeMeta.labelKey];

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
  }, [theme]);

  useEffect(() => {
    window.scrollTo({ top: 0, left: 0, behavior: "auto" });
  }, [tab, user]);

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

  useEffect(() => {
    if (!liveMessage) return;
    const timer = window.setTimeout(() => setLiveMessage(""), 4200);
    return () => window.clearTimeout(timer);
  }, [liveMessage]);

  const announce = useCallback((msg: string) => {
    setLiveMessage(msg);
  }, []);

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

  const toggleLang = () => setLang((prev) => (prev === "en" ? "hi" : "en"));
  const toggleTheme = () => setTheme((prev) => (prev === "light" ? "dark" : "light"));
  const dismissSplash = useCallback(() => setSplashOpen(false), []);

  if (!user) {
    return (
      <>
        <LoginScreen
          t={t}
          lang={lang}
          theme={theme}
          username={username}
          password={password}
          signingIn={signingIn}
          loginError={loginError}
          onUsername={setUsername}
          onPassword={setPassword}
          onSubmit={handleLogin}
          onToggleLang={toggleLang}
          onToggleTheme={toggleTheme}
          onHelp={() => setHelpOpen(true)}
          onDocs={() => setDocsOpen(true)}
          onReplayIntro={() => setSplashOpen(true)}
          splashOpen={splashOpen}
          onSplashDone={dismissSplash}
        />
        <DocsModal open={docsOpen} onClose={() => setDocsOpen(false)} />
        <HelpSopModal open={helpOpen} onClose={() => setHelpOpen(false)} />
      </>
    );
  }

  return (
    <>
      <a href="#main-content" className="skip-link">
        {t.skipToContent}
      </a>

      <div className="app-shell">
        <aside className="sidebar">
          <div className="brand">
            <span className="brand-logo" aria-hidden="true">
              <Icon name="activity" size={21} strokeWidth={2.2} />
            </span>
            <span>
              <span className="brand-name">AushadhiPulse</span>
              <span className="brand-tagline">An intelligent supply system</span>
            </span>
          </div>

          <nav className="sidebar-section" aria-label="Role workspaces">
            <span className="sidebar-title">Workspaces</span>
            {TAB_ORDER.map((id) => (
              <button
                key={id}
                type="button"
                className="nav-item"
                aria-current={tab === id ? "page" : undefined}
                onClick={() => setTab(id)}
              >
                <span className="nav-icon" aria-hidden="true">
                  <WorkspaceIcon tab={id} />
                </span>
                <span className="nav-text">
                  <span className="nav-label">{t[TAB_META[id].labelKey]}</span>
                  <span className="nav-desc">{TAB_META[id].desc.split(",")[0]}</span>
                </span>
              </button>
            ))}
          </nav>

          <div className="sidebar-foot">
            <div className="user-card">
              <span className="avatar" aria-hidden="true">
                {user.username.slice(0, 2)}
              </span>
              <span className="user-meta">
                <span className="user-name">{user.username}</span>
                <span className="user-role">{roleLabel(user.role)}</span>
              </span>
            </div>
            <div className="sidebar-actions">
              <button type="button" className="ghost" onClick={toggleLang} aria-label="Switch language between English and Hindi">
                <Icon name="globe" size={15} />
                {lang === "en" ? "हिन्दी" : "English"}
              </button>
              <button type="button" className="ghost" onClick={toggleTheme} aria-label={theme === "light" ? t.themeDark : t.themeLight}>
                <Icon name={theme === "light" ? "moon" : "sun"} size={15} />
                {theme === "light" ? "Dark" : "Light"}
              </button>
            </div>
          </div>
        </aside>

        <div className="app-main">
          <header className="topbar">
            <div className="breadcrumb">
              <span>AushadhiPulse</span>
              <span className="crumb-sep" aria-hidden="true">
                /
              </span>
              <strong>{activeTitle}</strong>
            </div>
            <div className="topbar-actions">
              <span className="control-chip" title={user.region}>
                <span className="chip-label">
                  <Icon name="building" size={14} />
                  {user.facility_id ? "Facility scoped" : user.region}
                </span>
              </span>
              <button
                type="button"
                className="icon-btn topbar-lang"
                onClick={toggleLang}
                aria-label="Switch language between English and Hindi"
              >
                <Icon name="globe" size={16} />
              </button>
              <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={theme === "light" ? t.themeDark : t.themeLight}>
                <Icon name={theme === "light" ? "moon" : "sun"} size={17} />
              </button>
              <button type="button" className="icon-btn" onClick={() => setHelpOpen(true)} aria-label={t.helpSop}>
                <Icon name="help" size={17} />
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label={t.logout}
                onClick={async () => {
                  await api.logout();
                  offlineQueue.lock();
                  setUser(null);
                  announce("Signed out.");
                }}
              >
                <Icon name="logout" size={17} />
              </button>
            </div>
          </header>

          <nav className="mobile-nav" aria-label="Role workspaces">
            {TAB_ORDER.map((id) => (
              <button
                key={id}
                type="button"
                className="nav-item"
                aria-current={tab === id ? "page" : undefined}
                onClick={() => setTab(id)}
              >
                <WorkspaceIcon tab={id} />
                <span className="nav-label">{t[TAB_META[id].labelKey]}</span>
              </button>
            ))}
          </nav>

          <div aria-live="polite" className="sr-only">
            {liveMessage}
          </div>

          <main id="main-content" tabIndex={-1} className="page">
            <header className="page-header">
              <div>
                <p className="page-eyebrow">
                  <Icon name="shield" size={13} />
                  {roleLabel(user.role)} · {user.region}
                </p>
                <h1 className="page-title">{activeTitle}</h1>
                <p className="page-subtitle">{activeMeta.desc}</p>
              </div>
              <div className="page-actions">
                <span className="badge neutral">
                  <span className="badge-dot" aria-hidden="true" />
                  Simulated data
                </span>
              </div>
            </header>

            <Suspense
              fallback={
                <div className="page-stack" aria-busy="true">
                  <div className="card">
                    <div className="skeleton" style={{ width: "30%", height: "1.1rem" }} />
                    <div className="skeleton" style={{ width: "65%", marginTop: "0.8rem" }} />
                    <div className="skeleton" style={{ width: "45%", marginTop: "0.5rem" }} />
                  </div>
                  <div className="grid-kpis">
                    {[0, 1, 2, 3].map((item) => (
                      <div key={item} className="card">
                        <div className="skeleton" style={{ width: "60%" }} />
                        <div className="skeleton" style={{ width: "40%", height: "1.8rem", marginTop: "0.7rem" }} />
                      </div>
                    ))}
                  </div>
                </div>
              }
            >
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
          </main>

          <SiteFooter
            compact
            onOpenDocs={() => setDocsOpen(true)}
            onOpenHelp={() => setHelpOpen(true)}
          />
        </div>
      </div>

      {liveMessage && (
        <div className="toast-stack" aria-hidden="true">
          <div className="toast">
            <Icon name="info" size={16} />
            {liveMessage}
          </div>
        </div>
      )}

      <DocsModal open={docsOpen} onClose={() => setDocsOpen(false)} />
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
