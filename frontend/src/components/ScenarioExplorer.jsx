import { useEffect, useMemo, useState } from 'react';
import { FAULTS, LABELS } from '../labels';

const METRICS = {
  cpu_percent: 'CPU %',
  memory_percent: 'Memory %',
  latency_p95_ms: 'p95 latency (ms)',
  error_rate: 'Error rate',
  request_rate: 'Requests / s',
};
const W = 1000;
const H = 220;
const PAD = { l: 48, r: 8, t: 22, b: 24 };
const GRACE_S = 300; // same grace window the evaluator uses

const clock = (s) => {
  const d = Math.floor(s / 86400) + 1;
  const h = String(Math.floor((s % 86400) / 3600)).padStart(2, '0');
  const m = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
  return `Day ${d} ${h}:${m}`;
};

function hitsFault(inc, faults) {
  return faults.some(
    (f) => f.service === inc.service && inc.start <= f.end + GRACE_S && inc.end >= f.start
  );
}

function Chart({ data, values, faults, incidents }) {
  const n = values.length;
  const t1 = data.t0 + n * data.step_s;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const x = (t) => PAD.l + ((t - data.t0) / (t1 - data.t0)) * (W - PAD.l - PAD.r);
  const y = (v) => H - PAD.b - ((v - lo) / span) * (H - PAD.t - PAD.b);
  const path = values
    .map((v, i) => `${i ? 'L' : 'M'}${x(data.t0 + i * data.step_s).toFixed(1)},${y(v).toFixed(1)}`)
    .join('');
  const ticks = [];
  for (let t = Math.ceil(data.t0 / 21600) * 21600; t < t1; t += 21600) ticks.push(t);

  return (
    <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Metric with faults and incidents">
      {faults.map((f) => (
        <rect key={f.start} className="chart-fault" x={x(f.start)} y={PAD.t}
          width={Math.max(2, x(f.end) - x(f.start))} height={H - PAD.t - PAD.b}>
          <title>{`Injected ${f.kind} · ${clock(f.start)}–${clock(f.end)}`}</title>
        </rect>
      ))}
      {ticks.map((t) => (
        <g key={t}>
          <line className="chart-grid" x1={x(t)} x2={x(t)} y1={PAD.t} y2={H - PAD.b} />
          <text className="chart-tick" x={x(t)} y={H - 6} textAnchor="middle">{clock(t)}</text>
        </g>
      ))}
      <text className="chart-tick" x={PAD.l - 6} y={y(hi) + 4} textAnchor="end">{+hi.toPrecision(3)}</text>
      <text className="chart-tick" x={PAD.l - 6} y={y(lo)} textAnchor="end">{+lo.toPrecision(3)}</text>
      <path className="chart-line" d={path} />
      {incidents.map((inc) => {
        const ok = hitsFault(inc, faults);
        return (
          <rect key={inc.id} className={`chart-inc chart-inc--${ok ? 'tp' : 'fp'}`} x={x(inc.start)} y={4}
            width={Math.max(4, x(inc.end) - x(inc.start))} height={10} rx={2}>
            <title>{`${ok ? 'True' : 'False'} incident · ${inc.metrics.join(', ')} · ${clock(inc.start)}`}</title>
          </rect>
        );
      })}
    </svg>
  );
}

function ScenarioExplorer() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [service, setService] = useState('checkout-api');
  const [metric, setMetric] = useState('memory_percent');
  const [detector, setDetector] = useState('SeasonalCUSUM');

  useEffect(() => {
    fetch('/demo/scenario.json')
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`scenario.json ${r.status}`))))
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);

  const view = useMemo(() => {
    if (!data) return null;
    const faults = data.faults.filter((f) => f.service === service);
    const incidents = data.incidents[detector].filter((i) => i.service === service);
    const all = data.incidents[detector];
    const fp = all.filter((i) => !hitsFault(i, data.faults)).length;
    const caught = data.faults.filter((f) =>
      all.some((i) => i.service === f.service && i.start >= f.start && i.start <= f.end + GRACE_S)
    ).length;
    return { faults, incidents, fp, caught };
  }, [data, service, detector]);

  if (error) return <div className="api-error">Could not load demo scenario: {error}</div>;
  if (!data) return <div className="panel panel--loading">Loading scenario…</div>;

  return (
    <div className="panel">
      <div className="panel-header">
        <span className="panel-title">Scenario replay · seed {data.seed}</span>
        <span className="panel-note">
          {LABELS[detector]}: caught {view.caught}/{data.faults.length} faults, {view.fp} false
          incidents across 4 services
        </span>
      </div>
      <div className="controls">
        <div className="seg" role="group" aria-label="Detector">
          {Object.keys(LABELS).map((d) => (
            <button key={d} type="button" aria-pressed={d === detector}
              className={d === detector ? 'on' : ''} onClick={() => setDetector(d)}>
              {LABELS[d]}
            </button>
          ))}
        </div>
        <label>
          Service
          <select value={service} onChange={(e) => setService(e.target.value)}>
            {Object.keys(data.series).map((s) => <option key={s}>{s}</option>)}
          </select>
        </label>
        <label>
          Metric
          <select value={metric} onChange={(e) => setMetric(e.target.value)}>
            {Object.entries(METRICS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
      </div>
      <Chart data={data} values={data.series[service][metric]} faults={view.faults} incidents={view.incidents} />
      <div className="legend">
        <span><i className="sw sw--fault" />Injected fault (ground truth)</span>
        <span><i className="sw sw--tp" />Incident overlapping a fault</span>
        <span><i className="sw sw--fp" />False incident</span>
        <span className="muted">A fault counts as detected only if an incident opens during it.</span>
      </div>
      <ul className="fault-list">
        {view.faults.map((f) => {
          const inc = view.incidents.find((i) => i.start >= f.start && i.start <= f.end + GRACE_S);
          return (
            <li key={f.start}>
              <span className="fault-kind">{FAULTS[f.kind]}</span>
              <span>{clock(f.start)} · {Math.round((f.end - f.start) / 60)} min</span>
              <span className={inc ? 'ok' : 'miss'}>
                {inc ? `detected after ${inc.start - f.start}s via ${inc.metrics.join(', ')}` : 'missed'}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default ScenarioExplorer;
