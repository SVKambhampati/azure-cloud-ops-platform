import { API_BASE } from './api';
import Header from './components/Header';
import { DetectorTable, Headline } from './components/Results';
import ScenarioExplorer from './components/ScenarioExplorer';
import LiveFeed from './components/LiveFeed';
import './App.css';

const PIPELINE = [
  ['Producers', 'POST /api/telemetry · function key · batch ≤500'],
  ['Event Hubs', '4 partitions keyed by service'],
  ['Consumer Function', 'Seasonal + CUSUM detection · incident grouping'],
  ['Table Storage', 'Inverted-timestamp keys · state per service'],
  ['Dashboard', 'GET /api/events · /api/incidents'],
];

function App() {
  const live = Boolean(API_BASE);
  return (
    <div className="app">
      <Header live={live} />
      <main className="main">
        <section className="section">
          <h1 className="title">Streaming anomaly detection on Azure</h1>
          <p className="lede">
            Telemetry flows through Event Hubs into a Functions consumer that learns each
            service's daily baseline and flags drift with CUSUM. Every number below comes from
            re-runnable benchmarks against labeled, injected faults.
          </p>
          <Headline />
        </section>

        {live && (
          <section className="section">
            <h3 className="section-label">Live</h3>
            <LiveFeed />
          </section>
        )}

        <section className="section">
          <h3 className="section-label">See it work</h3>
          <ScenarioExplorer />
        </section>

        <section className="section">
          <h3 className="section-label">Benchmark</h3>
          <DetectorTable />
        </section>

        <section className="section">
          <h3 className="section-label">Pipeline</h3>
          <ol className="pipeline">
            {PIPELINE.map(([name, desc]) => (
              <li key={name}>
                <span className="strong">{name}</span>
                <span className="muted">{desc}</span>
              </li>
            ))}
          </ol>
        </section>
      </main>
    </div>
  );
}

export default App;
