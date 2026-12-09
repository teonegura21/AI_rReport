// The cockpit (docs/plan.md, §8.2). Its views arrive phase by phase; until
// then this shell names each one and the phase it arrives in, so that the
// build, the types, the lint and the tests run from the first commit.

export interface View {
  readonly name: string;
  readonly purpose: string;
  readonly arrives: string; // the roadmap phase (docs/roadmap.md)
}

export const VIEWS: readonly View[] = [
  { name: "Inbox", purpose: "what you captured, its status and its digest", arrives: "A4" },
  { name: "Chat and voice", purpose: "answers whose every citation is verified", arrives: "A5 and A10" },
  { name: "Briefings", purpose: "the morning's audio, map and dossiers", arrives: "A8" },
  { name: "Entities", purpose: "who asserted what, and when", arrives: "A9" },
  { name: "Memory", purpose: "what Alfred knows of you, to correct", arrives: "A9" },
  { name: "Skills", purpose: "the skills Alfred proposes, for you to approve", arrives: "A17" },
  { name: "Privacy and ops", purpose: "everything that left the box, and the switch that stops it", arrives: "A9" },
];

export function App() {
  return (
    <main>
      <h1>Alfred</h1>
      <ul aria-label="Views">
        {VIEWS.map((view) => (
          <li key={view.name}>
            <strong>{view.name}</strong>: {view.purpose} <small>(arrives in {view.arrives})</small>
          </li>
        ))}
      </ul>
    </main>
  );
}
