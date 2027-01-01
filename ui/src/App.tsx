import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { agentApi, api, ASK_AGENT, authApi, diagnosticsApi, OFFLINE, reachable, SIGNED_OUT, type Me, type StatusResult } from "./api";
import { MeContext, SignIn, can } from "./auth";
import Home from "./pages/Home";
import Tree from "./pages/Tree";
import BrickCheck from "./BrickCheck";
import AgentPanel from "./AgentPanel";
import Settings from "./pages/Settings";
import DataSources from "./pages/DataSources";
import Mechanical from "./pages/Mechanical";
import Utilities from "./pages/Utilities";
import Publish from "./pages/Publish";
import DataQuality from "./pages/DataQuality";
import DataIntegration from "./pages/DataIntegration";
import Trends from "./pages/Trends";
import PointCheck from "./pages/PointCheck";
import Activity from "./pages/Activity";
import Ask from "./pages/Ask";
import Diagnostics, { DIAGNOSTICS_CHANGED } from "./pages/Diagnostics";
import Wiki from "./pages/Wiki";
import {
  BookOpen,
  BrushCleaning,
  Building2,
  ChartLine,
  Fan,
  Gauge,
  History as HistoryIcon,
  House,
  Link2,
  ListChecks,
  MessageCircleQuestionMark,
  Plug,
  Settings as SettingsIcon,
  ShieldCheck,
  Stethoscope,
  Upload,
} from "lucide-react";
import HelpButton from "./Help";
import Tips from "./Tips";
import { Loading } from "./States";

// The main workflows: every one of them in view down the left side, in the
// order the work goes (decisions 2026-12-07; a dropdown up top before that,
// and still on a narrow window). What is inside each one is that workflow's
// own navigation. Each has an icon in front of its name down the side
// (0.49.2): the name stays, since no picture says "Data integration".
const WORKFLOWS = [
  { key: "home", icon: House, label: "Home", home: "/home", match: ["/home"], group: "" },
  { key: "spatial", icon: Building2, label: "Spatial", home: "/tree", match: ["/tree"], group: "Model" },
  { key: "mechanical", icon: Fan, label: "Mechanical", home: "/mechanical", match: ["/mechanical"], group: "Model" },
  { key: "utilities", icon: Gauge, label: "Utilities", home: "/utilities", match: ["/utilities"], group: "Model" },
  { key: "wiki", icon: BookOpen, label: "Wiki", home: "/wiki", match: ["/wiki"], group: "Model" },
  // was "Ontology check" (0.17.7 to 0.46.0); the old address still opens it
  { key: "ontology", icon: ShieldCheck, label: "Model check", home: "/model-check", match: ["/model-check", "/ontology-check"], group: "Model" },
  // the data's path: where it comes from, how it is joined to the model, how
  // good it is, then what is published
  { key: "datasources", icon: Plug, label: "Data sources", home: "/datasources", match: ["/datasources"], group: "Point data" },
  { key: "integration", icon: Link2, label: "Data integration", home: "/integration", match: ["/integration"], group: "Point data" },
  { key: "quality", icon: BrushCleaning, label: "Data quality", home: "/quality", match: ["/quality"], group: "Point data" },
  { key: "trends", icon: ChartLine, label: "Trends", home: "/trends", match: ["/trends"], group: "Point data" },
  // what wants a person on the points once they are integrated (0.46.1; was
  // Needs attention on Data integration's Points tab, 0.45.3 to 0.46.0)
  { key: "pointcheck", icon: ListChecks, label: "Point check", home: "/point-check", match: ["/point-check"], group: "Point data" },
  { key: "publish", icon: Upload, label: "Publish", home: "/publish", match: ["/publish"], group: " " },
  // questions answered from what is published (0.46.0): every signed-in user's
  { key: "ask", icon: MessageCircleQuestionMark, label: "Ask", home: "/ask", match: ["/ask"], group: " " },
  // who changed what (0.26.0)
  { key: "activity", icon: HistoryIcon, label: "Activity", home: "/activity", match: ["/activity"], group: " " },
  { key: "settings", icon: SettingsIcon, label: "Settings", home: "/settings", match: ["/settings"], group: " " },
  // how the install itself is doing (0.24.0): an admin's, and so only in an admin's menu
  { key: "diagnostics", icon: Stethoscope, label: "Diagnostics", home: "/diagnostics", match: ["/diagnostics"], group: " ", admin: true },
];
const GROUPS = [...new Set(WORKFLOWS.map((w) => w.group))];
const workflowsFor = (me: Me | null) => WORKFLOWS.filter((w) => !("admin" in w && w.admin) || can(me, "admin"));

// `warnings`: how many figures are past their warning line now (Diagnostics);
// an admin sees the count beside Diagnostics from any page.
function SideNav({ me, warnings }: { me: Me; warnings: number }) {
  const mine = workflowsFor(me);
  return (
    <aside className="side" aria-label="workflows">
      {GROUPS.map((g) => (
        <div key={g} className="side-group">
          {g.trim() ? <div className="side-title">{g}</div> : null}
          {mine
            .filter((w) => w.group === g)
            .map((w) => (
              <NavLink key={w.key} to={w.home}>
                <w.icon size={16} strokeWidth={1.75} aria-hidden="true" />
                {w.label}
                {w.key === "diagnostics" && warnings ? (
                  <span className="side-mark" title={`${warnings} ${warnings === 1 ? "warning" : "warnings"}`}>
                    {warnings}
                    <span className="sr-only"> {warnings === 1 ? "warning" : "warnings"}</span>
                  </span>
                ) : null}
              </NavLink>
            ))}
        </div>
      ))}
    </aside>
  );
}

// The Help button for whichever workflow is showing (if it has help yet).
function WorkflowHelp() {
  const loc = useLocation();
  const current = WORKFLOWS.find((w) => w.match.some((m) => loc.pathname.startsWith(m))) ?? WORKFLOWS[0];
  return <HelpButton topic={current.key} />;
}

function WorkflowPicker({ me }: { me: Me }) {
  const loc = useLocation();
  const nav = useNavigate();
  const current = WORKFLOWS.find((w) => w.match.some((m) => loc.pathname.startsWith(m))) ?? WORKFLOWS[0];
  return (
    <select
      className="workflow"
      value={current.key}
      onChange={(e) => nav(WORKFLOWS.find((w) => w.key === e.target.value)?.home ?? "/home")}
      aria-label="workflow"
      title="workflow"
    >
      {workflowsFor(me).map((w) => (
        <option key={w.key} value={w.key}>
          {w.label}
        </option>
      ))}
    </select>
  );
}

export default function App() {
  // undefined: still asking who is signed in; null: no one.
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  // why the sign-in page is showing, when Plenum ended the session itself
  const [ended, setEnded] = useState<string | null>(null);
  const [offline, setOffline] = useState(false);
  const meRef = useRef<Me | null | undefined>(undefined);
  useEffect(() => {
    meRef.current = me;
  }, [me]);

  useEffect(() => {
    authApi
      .me()
      .then(setMe)
      .catch(() => setMe(null));
    // A 401 on any request: the session ended (idle, expired, signed out
    // elsewhere, role changed). Say so, instead of a bare sign-in page.
    const out = () => {
      const was = meRef.current;
      if (was) {
        const idle = was.idle_hours ? ` Plenum signs you out after ${was.idle_hours} hours without activity.` : "";
        setEnded(`Your session ended.${idle} Sign in to continue.`);
      }
      setMe(null);
    };
    const down = () => setOffline(true);
    window.addEventListener(SIGNED_OUT, out);
    window.addEventListener(OFFLINE, down);
    return () => {
      window.removeEventListener(SIGNED_OUT, out);
      window.removeEventListener(OFFLINE, down);
    };
  }, []);

  // Coming back to the tab: ask who is signed in, so a session that ended
  // while the tab sat open shows at once and not on the first click. Only on
  // return, never on a timer: every ask counts as activity, and a timer
  // would keep a forgotten tab signed in for good.
  const asked = useRef(0);
  useEffect(() => {
    const back = () => {
      if (document.visibilityState !== "visible" || !meRef.current) return;
      if (Date.now() - asked.current < 30_000) return;
      asked.current = Date.now();
      authApi.me().catch(() => undefined); // a 401 or no answer raises its own event
    };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => {
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", back);
    };
  }, []);

  // While Plenum cannot be reached, ask until it answers; then check the
  // session, which may have ended meanwhile.
  useEffect(() => {
    if (!offline) return;
    const t = setInterval(() => {
      void reachable().then((ok) => {
        if (!ok) return;
        setOffline(false);
        if (meRef.current) authApi.me().catch(() => undefined);
        else if (meRef.current === null) authApi.me().then(setMe).catch(() => undefined);
      });
    }, 5000);
    return () => clearInterval(t);
  }, [offline]);

  const banner = offline ? (
    <div className="offline" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      Can't reach Plenum. Retrying…
    </div>
  ) : null;
  if (me === undefined) return banner;
  if (me === null)
    return (
      <>
        {banner}
        <SignIn
          note={ended}
          onSignedIn={(m) => {
            setEnded(null);
            setMe(m);
          }}
        />
      </>
    );
  return (
    <MeContext.Provider value={me}>
      <Shell me={me} banner={banner} onSignedOut={() => setMe(null)} />
    </MeContext.Provider>
  );
}

function Shell({ me, banner, onSignedOut }: { me: Me; banner: ReactNode; onSignedOut: () => void }) {
  const [status, setStatus] = useState<StatusResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // the agent's panel: as the person left it; before they have ever opened or
  // closed it, open only once a model is connected, so a first visit is not
  // half a page of "not configured"
  const [agentOpen, setAgentOpen] = useState(() => localStorage.getItem("draft.agent") === "open");
  const showAgent = (open: boolean) => {
    localStorage.setItem("draft.agent", open ? "open" : "closed");
    setAgentOpen(open);
  };
  useEffect(() => {
    if (localStorage.getItem("draft.agent") || !can(me, "operator")) return;
    agentApi
      .config()
      .then((c) => (c.configured && !localStorage.getItem("draft.agent") ? setAgentOpen(true) : undefined))
      .catch(() => undefined);
  }, [me]);
  useEffect(() => {
    api.status().then(setStatus).catch((e) => setErr(String(e.message)));
  }, []);
  // Home's "ask the agent": show the panel, which takes the text from there
  useEffect(() => {
    const ask = () => showAgent(true);
    window.addEventListener(ASK_AGENT, ask);
    return () => window.removeEventListener(ASK_AGENT, ask);
  }, []);
  // Diagnostics' warnings, for the mark in the menu: asked when an admin
  // moves to another page and when the Diagnostics page has read them, never
  // on a timer (a timer would keep a forgotten tab signed in).
  const [warnings, setWarnings] = useState(0);
  const { pathname } = useLocation();
  const admin = can(me, "admin");
  useEffect(() => {
    if (!admin) return;
    const ask = () =>
      void diagnosticsApi
        .warnings()
        .then((r) => setWarnings(r.warnings.length))
        .catch(() => undefined);
    ask();
    window.addEventListener(DIAGNOSTICS_CHANGED, ask);
    return () => window.removeEventListener(DIAGNOSTICS_CHANGED, ask);
  }, [admin, pathname]);
  const entities = status?.by_class.reduce((n, c) => n + c.entities, 0) ?? 0;
  return (
    <div className="shell">
      <Tips />
      <nav className="nav">
        <Link className="brand" to="/home" title="Home">
          <picture>
            <source media="(prefers-color-scheme: dark)" srcSet="/plenum-mark-dark.svg" />
            <img className="mark" src="/plenum-mark.svg" alt="" />
          </picture>
          <span title="Grounded Data Foundation for Buildings">
            Plenum <span className="gdf">GDF</span>
          </span>
        </Link>
        <WorkflowPicker me={me} />
        <div className="spacer" />
        <div className="foot">
          {err ? (
            <span className="err">{err}</span>
          ) : status ? (
            <>
              <span>{entities} entities</span>
              {status.simulated_values ? (
                <span
                  className="pill advisory simulated"
                  title="The sample building's values are made up by `plenum demo values`. No device is read, and a few faults are planted in them on purpose for Data quality to find."
                >
                  Simulated values
                </span>
              ) : null}
              {status.migrations_pending.length ? (
                <span className="err">
                  {status.migrations_pending.length} migration(s) pending — run <code>plenum migrate</code>
                </span>
              ) : null}
            </>
          ) : (
            <Loading inline />
          )}
        </div>
        <WorkflowHelp />
        {can(me, "operator") ? (
          <button className="agent-toggle" aria-pressed={agentOpen} onClick={() => showAgent(!agentOpen)}>
            {agentOpen ? "Hide agent" : "Show agent"}
          </button>
        ) : null}
        <div className="foot who" title={`signed in as ${me.username} (${me.role})`}>
          {me.username} · {me.role}
          <button
            className="small"
            onClick={() =>
              void authApi
                .logout()
                .catch(() => undefined)
                .finally(onSignedOut)
            }
          >
            Sign out
          </button>
        </div>
      </nav>
      {banner}
      <SideNav me={me} warnings={warnings} />
      <main className="main">
        <Routes>
          <Route path="/" element={<Navigate to="/home" replace />} />
          <Route path="/home" element={<Home />} />
          <Route path="/tree" element={<Tree />} />
          <Route path="/model-check" element={<BrickCheck />} />
          <Route path="/ontology-check" element={<Navigate to="/model-check" replace />} />
          <Route path="/brick-check" element={<Navigate to="/model-check" replace />} />
          <Route path="/completeness" element={<Navigate to="/model-check" replace />} />
          <Route path="/mechanical" element={<Mechanical />} />
          <Route path="/utilities" element={<Utilities />} />
          <Route path="/wiki" element={<Wiki />} />
          <Route path="/wiki/:building" element={<Wiki />} />
          <Route path="/publish" element={<Publish />} />
          <Route path="/integration" element={<DataIntegration />} />
          <Route path="/quality" element={<DataQuality />} />
          <Route path="/trends" element={<Trends />} />
          <Route path="/point-check" element={<PointCheck />} />
          <Route path="/datasources" element={<DataSources />} />
          <Route path="/connections" element={<Navigate to="/datasources" replace />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/activity" element={<Activity />} />
          <Route path="/ask" element={<Ask />} />
          <Route path="/diagnostics" element={<Diagnostics />} />
        </Routes>
      </main>
      {can(me, "operator") ? <AgentPanel open={agentOpen} onClose={() => showAgent(false)} /> : null}
    </div>
  );
}
