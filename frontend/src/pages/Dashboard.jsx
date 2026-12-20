import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Boxes, CheckCircle2, UserCheck, Wrench, CalendarClock, AlertTriangle } from 'lucide-react';
import { apiService } from '../services/api';
import PageContainer from '../components/PageContainer';

// Fetch several lists at once; a list the user's role can't read just comes back empty.
async function loadAll() {
  const names = ['assets', 'allocations?status=active', 'allocations/overdue', 'bookings', 'maintenance-requests', 'users'];
  const results = await Promise.allSettled(names.map((n) => apiService.get(n)));
  return results.map((r) => (r.status === 'fulfilled' && Array.isArray(r.value) ? r.value : []));
}

function StatCard({ icon: Icon, label, value, tone, to }) {
  const body = (
    <div className="p-5 bg-white dark:bg-surface-800 border border-surface-200 dark:border-surface-700 rounded-lg shadow-sm flex items-center gap-4 hover:border-brand-teal transition-colors">
      <div className={`p-2.5 rounded-md ${tone}`}><Icon className="w-5 h-5" /></div>
      <div>
        <p className="text-sm text-surface-500">{label}</p>
        <p className="text-2xl font-bold text-surface-900 dark:text-white">{value}</p>
      </div>
    </div>
  );
  return to ? <Link to={to}>{body}</Link> : body;
}

const fmt = (d) => new Date(d).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

export default function Dashboard() {
  const [data, setData] = useState(null);

  useEffect(() => {
    loadAll().then(([assets, active, overdue, bookings, maintenance, users]) =>
      setData({ assets, active, overdue, bookings, maintenance, users }));
  }, []);

  if (!data) return <PageContainer title="Overview" loading />;

  const assetById = Object.fromEntries(data.assets.map((a) => [a.id, a]));
  const userById = Object.fromEntries(data.users.map((u) => [u.id, u]));
  const count = (status) => data.assets.filter((a) => a.status === status).length;
  const upcoming = data.bookings
    .filter((b) => ['upcoming', 'ongoing'].includes(b.effective_status))
    .sort((a, b) => new Date(a.start_time) - new Date(b.start_time));
  const openMaintenance = data.maintenance.filter((m) => !['resolved', 'rejected'].includes(m.status));
  const overdueIds = new Set(data.overdue.map((a) => a.id));
  const recent = [...data.active].sort((a, b) => new Date(b.allocated_at) - new Date(a.allocated_at)).slice(0, 6);

  const holder = (a) => (a.employee_id ? userById[a.employee_id]?.full_name ?? `Employee #${a.employee_id}` : `Department #${a.department_id}`);

  return (
    <PageContainer title="Overview" description="Where every asset is right now.">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4 mb-8">
        <StatCard icon={Boxes} label="Total assets" value={data.assets.length} tone="bg-surface-100 text-surface-700" to="/assets" />
        <StatCard icon={CheckCircle2} label="Available" value={count('available')} tone="bg-emerald-100 text-emerald-700" to="/assets" />
        <StatCard icon={UserCheck} label="Allocated" value={count('allocated')} tone="bg-teal-100 text-teal-700" to="/allocation" />
        <StatCard icon={Wrench} label="Open maintenance" value={openMaintenance.length} tone="bg-amber-100 text-amber-700" to="/maintenance" />
        <StatCard icon={CalendarClock} label="Upcoming bookings" value={upcoming.length} tone="bg-sky-100 text-sky-700" to="/booking" />
        <StatCard icon={AlertTriangle} label="Overdue returns" value={data.overdue.length} tone="bg-rose-100 text-rose-700" to="/allocation" />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
        <div className="xl:col-span-2 bg-white dark:bg-surface-800 border border-surface-200 dark:border-surface-700 rounded-lg shadow-sm">
          <h3 className="font-semibold px-6 py-4 border-b border-surface-200 dark:border-surface-700">Recent allocations</h3>
          {recent.length === 0 ? (
            <p className="px-6 py-8 text-sm text-surface-500">No active allocations.</p>
          ) : (
            <table className="w-full text-sm">
              <thead className="text-left text-surface-500 bg-surface-50 dark:bg-surface-900">
                <tr><th className="px-6 py-3">Asset</th><th className="px-6 py-3">Held by</th><th className="px-6 py-3">Due back</th></tr>
              </thead>
              <tbody className="divide-y divide-surface-100 dark:divide-surface-700">
                {recent.map((a) => {
                  const asset = assetById[a.asset_id];
                  return (
                    <tr key={a.id}>
                      <td className="px-6 py-3">
                        <span className="font-medium">{asset?.name ?? `Asset #${a.asset_id}`}</span>
                        {asset && <span className="ml-2 text-xs text-surface-500 font-mono">{asset.asset_tag}</span>}
                      </td>
                      <td className="px-6 py-3">{holder(a)}</td>
                      <td className="px-6 py-3">
                        {a.expected_return_date ?? '—'}
                        {overdueIds.has(a.id) && <span className="ml-2 px-2 py-0.5 rounded text-xs bg-rose-100 text-rose-700">overdue</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        <div className="bg-white dark:bg-surface-800 border border-surface-200 dark:border-surface-700 rounded-lg shadow-sm">
          <h3 className="font-semibold px-6 py-4 border-b border-surface-200 dark:border-surface-700">Next bookings</h3>
          {upcoming.length === 0 ? (
            <p className="px-6 py-8 text-sm text-surface-500">Nothing booked.</p>
          ) : (
            <ul className="divide-y divide-surface-100 dark:divide-surface-700">
              {upcoming.slice(0, 5).map((b) => (
                <li key={b.id} className="px-6 py-3 text-sm">
                  <p className="font-medium">{assetById[b.asset_id]?.name ?? `Asset #${b.asset_id}`} · {b.purpose || 'Booking'}</p>
                  <p className="text-surface-500">{fmt(b.start_time)} – {new Date(b.end_time).toLocaleTimeString([], { timeStyle: 'short' })}</p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </PageContainer>
  );
}
