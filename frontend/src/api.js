// Set VITE_API_BASE (e.g. https://<app>.azurewebsites.net/api) for live mode;
// without it the dashboard replays a held-out benchmark scenario.
export const API_BASE = import.meta.env.VITE_API_BASE?.replace(/\/$/, '');

async function get(path) {
  const res = await fetch(`${API_BASE}${path}`);
  if (!res.ok) throw new Error(`${path} failed (${res.status})`);
  return res.json();
}

export const getEvents = (limit = 50) => get(`/events?limit=${limit}`);
export const getIncidents = (limit = 50) => get(`/incidents?limit=${limit}`);
