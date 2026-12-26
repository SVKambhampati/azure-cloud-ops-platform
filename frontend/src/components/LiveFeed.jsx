import { useEffect, useState } from 'react';
import { getEvents, getIncidents } from '../api';

const time = (s) => new Date(s * 1000).toLocaleTimeString('en-US', { hour12: false });

function LiveFeed({ interval = 10000 }) {
  const [events, setEvents] = useState([]);
  const [incidents, setIncidents] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = () =>
      Promise.all([getEvents(50), getIncidents(20)])
        .then(([e, i]) => {
          if (!alive) return;
          setEvents(e);
          setIncidents(i);
          setError(null);
        })
        .catch((err) => alive && setError(err.message));
    load();
    const id = setInterval(load, interval);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [interval]);

  return (
    <>
      {error && <div className="api-error">API error: {error}</div>}
      <div className="two-col">
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Incidents</span>
            <span className="panel-note">{incidents.length}</span>
          </div>
          <ul className="log">
            {incidents.map((i) => (
              <li key={i.id}>
                <span className="mono">{time(i.start)}</span>
                <span className="strong">{i.service}</span>
                <span>{i.metrics.join(', ')}</span>
                <span className="muted">{i.alarms} alarms · {Math.round((i.end - i.start) / 60)} min</span>
              </li>
            ))}
            {!incidents.length && <li className="muted">No incidents</li>}
          </ul>
        </div>
        <div className="panel">
          <div className="panel-header">
            <span className="panel-title">Latest samples</span>
          </div>
          <ul className="log">
            {events.map((e) => (
              <li key={`${e.service}-${e.timestamp}`} className={e.anomalies.length ? 'bad' : ''}>
                <span className="mono">{time(e.timestamp)}</span>
                <span className="strong">{e.service}</span>
                <span className="mono">
                  cpu {e.metrics.cpu_percent?.toFixed(0)}% · p95 {e.metrics.latency_p95_ms?.toFixed(0)}ms
                </span>
                <span className="muted">{e.anomalies.join(', ') || 'normal'}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </>
  );
}

export default LiveFeed;
