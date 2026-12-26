import detection from '../../../results/detection.json';
import query from '../../../results/query.json';
import { FAULTS, LABELS } from '../labels';

const ORDER = Object.keys(LABELS);

const pct = (x) => `${(x * 100).toFixed(1)}%`;
const ms = (x) => (x >= 1000 ? `${(x / 1000).toFixed(1)} s` : `${x.toFixed(1)} ms`);

export function Headline() {
  const r = detection.results;
  const before = r.StaticThreshold;
  const after = r.SeasonalCUSUM;
  const big = query.latest_50_read.at(-1);
  const tiles = [
    { label: 'Detection F1', from: before.f1.toFixed(3), to: after.f1.toFixed(3) },
    { label: 'Faults caught (recall)', from: pct(before.recall), to: pct(after.recall) },
    {
      label: 'False incidents / service-day',
      from: before.false_incidents_per_service_day.toFixed(3),
      to: after.false_incidents_per_service_day.toFixed(3),
    },
    {
      label: `Dashboard read at ${big.events.toLocaleString()} events`,
      from: ms(big.blob_scan_ms),
      to: ms(big.table_all_services_ms),
    },
  ];
  return (
    <div className="tiles">
      {tiles.map((t) => (
        <div key={t.label} className="tile">
          <span className="tile-label">{t.label}</span>
          <span className="tile-to">{t.to}</span>
          <span className="tile-from">from {t.from}</span>
        </div>
      ))}
    </div>
  );
}

export function DetectorTable() {
  const { meta, results } = detection;
  const kinds = Object.keys(results.SeasonalCUSUM.recall_by_fault);
  return (
    <div className="panel">
      <div className="panel-header">
        <span className="panel-title">Detector comparison</span>
        <span className="panel-note">
          {meta.scenarios} held-out scenarios · {meta.faults} injected faults ·{' '}
          {meta.points.toLocaleString()} samples
        </span>
      </div>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Detector</th>
              <th>Precision</th>
              <th>Recall</th>
              <th>F1</th>
              <th>Median TTD</th>
              {kinds.map((k) => (
                <th key={k}>{FAULTS[k] ?? k}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ORDER.map((d) => {
              const r = results[d];
              return (
                <tr key={d} className={d === 'SeasonalCUSUM' ? 'row-best' : ''}>
                  <td>{LABELS[d]}</td>
                  <td>{r.precision.toFixed(3)}</td>
                  <td>{r.recall.toFixed(3)}</td>
                  <td className="strong">{r.f1.toFixed(3)}</td>
                  <td>{r.median_ttd_s}s</td>
                  {kinds.map((k) => (
                    <td key={k}>
                      <span className="bar" style={{ '--v': r.recall_by_fault[k] }} />
                      {pct(r.recall_by_fault[k])}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="panel-foot">
        Both adaptive detectors were grid-searched on separate tuning seeds (0–19). Static
        thresholds are the original project's rules. Reproduce with{' '}
        <code>python -m benchmarks.detection_eval</code>.
      </p>
    </div>
  );
}
