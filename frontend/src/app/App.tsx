import { NavLink, Navigate, Route, Routes } from "react-router-dom";

const sections = [
  { path: "/analyzer", label: "Analyzer" },
  { path: "/profile", label: "Profile" },
  { path: "/matches", label: "Matches" },
  { path: "/history", label: "History" },
];

export default function App() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
          <NavLink className="text-xl font-semibold tracking-tight" to="/analyzer">
            DevReady
          </NavLink>
          <nav aria-label="Main navigation" className="flex gap-5 text-sm text-slate-300">
            {sections.map((section) => (
              <NavLink
                className={({ isActive }) =>
                  isActive ? "text-white" : "transition hover:text-white"
                }
                key={section.path}
                to={section.path}
              >
                {section.label}
              </NavLink>
            ))}
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-6 py-12">
        <Routes>
          <Route element={<Section title="GitHub Analyzer" />} path="/analyzer" />
          <Route element={<Section title="Profile" />} path="/profile" />
          <Route element={<Section title="Job Matches" />} path="/matches" />
          <Route element={<Section title="Analysis History" />} path="/history" />
          <Route element={<Navigate replace to="/analyzer" />} path="*" />
        </Routes>
      </main>
    </div>
  );
}

function Section({ title }: { title: string }) {
  return (
    <section>
      <h1 className="text-3xl font-semibold">{title}</h1>
      <p className="mt-3 text-slate-400">This feature is ready to be implemented.</p>
    </section>
  );
}
