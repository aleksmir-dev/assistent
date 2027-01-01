// app/core/analytics/front/ui.tsx
//
// Админ-экран «Веб-аналитика»: сводка за период, трафик по дням,
// источники, устройства, гео, живая лента.

import { useCallback, useEffect, useState } from "react";
import { Button, Card, CardBody, CardHeader, Empty, Loading, call, errorText, useAuth } from "@neurocad/module-entry";

type Summary = {
  range: { days: number; from: string; to: string };
  views: number; views_prev: number; views_growth: number | null;
  uniques: number; sessions: number; registrations: number;
  reg_conversion: number;
  users: { total: number; pro: number; active_7d: number; verified: number; pro_share: number };
  content: { published_posts: number; chats: number };
  promos_left: number;
};
type Point = { date: string; views: number; uniques: number; registrations: number };
type SourceRow = { source: string; views: number; uniques: number; share: number };
type PageRow = { path: string; views: number; uniques: number; avg_ms: number };
type Tech = { devices: { name: string; views: number }[]; browsers: { name: string; views: number }[]; os: { name: string; views: number }[] };
type Geo = { countries: { name: string; views: number }[]; cities: { name: string; views: number }[] };
type Live = { visitors: number; events: { path: string; source: string; city: string; device: string; ts: number }[] };

const fmt = (n: number | null | undefined) => (n == null ? "—" : n.toLocaleString("ru-RU"));
const growth = (g: number | null) => (g == null ? "—" : `${g > 0 ? "+" : ""}${g}%`);

export function AnalyticsScreen() {
  const { user } = useAuth();
  const isAdmin = (user?.role ?? "") === "admin";
  const [days, setDays] = useState(30);
  const [sum, setSum] = useState<Summary | null>(null);
  const [series, setSeries] = useState<Point[]>([]);
  const [sources, setSources] = useState<SourceRow[]>([]);
  const [pages, setPages] = useState<PageRow[]>([]);
  const [tech, setTech] = useState<Tech | null>(null);
  const [geo, setGeo] = useState<Geo | null>(null);
  const [live, setLive] = useState<Live | null>(null);
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    try {
      setErr("");
      const [s, ts, src, pg, tc, gg, lv] = await Promise.all([
        call<Summary>("GET", `/api/analytics/summary?days=${days}`),
        call<Point[]>("GET", `/api/analytics/timeseries?days=${days}`),
        call<SourceRow[]>("GET", `/api/analytics/sources?days=${days}`),
        call<PageRow[]>("GET", `/api/analytics/pages?days=${days}`),
        call<Tech>("GET", `/api/analytics/tech?days=${days}`),
        call<Geo>("GET", `/api/analytics/geo?days=${days}`),
        call<Live>("GET", "/api/analytics/live"),
      ]);
      setSum(s); setSeries(ts); setSources(src); setPages(pg); setTech(tc); setGeo(gg); setLive(lv);
    } catch (e) {
      setErr(errorText(e));
    }
  }, [days]);

  useEffect(() => { if (isAdmin) void load(); }, [isAdmin, load]);

  if (!isAdmin) return <Card><CardBody><Empty>Раздел доступен только администратору</Empty></CardBody></Card>;
  if (err) return <Card><CardBody>{err}</CardBody></Card>;
  if (!sum) return <Loading label="Загрузка аналитики…" />;

  const maxViews = Math.max(1, ...series.map((p) => p.views));

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card>
        <CardHeader>
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <b>Веб-аналитика</b>
            <span style={{ opacity: 0.7 }}>{sum.range.from} — {sum.range.to}</span>
            <span style={{ flex: 1 }} />
            {[7, 30, 90].map((d) => (
              <Button key={d} onClick={() => setDays(d)} disabled={days === d}>{d} дн.</Button>
            ))}
            <Button onClick={() => void load()}>Обновить</Button>
          </div>
        </CardHeader>
        <CardBody>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 12 }}>
            <Metric label="Просмотры" value={fmt(sum.views)} sub={growth(sum.views_growth)} />
            <Metric label="Уникальные" value={fmt(sum.uniques)} />
            <Metric label="Визиты" value={fmt(sum.sessions)} />
            <Metric label="Регистрации" value={fmt(sum.registrations)} sub={`${sum.reg_conversion}%`} />
            <Metric label="Пользователей" value={fmt(sum.users.total)} sub={`Pro: ${sum.users.pro} (${sum.users.pro_share}%)`} />
            <Metric label="Активны 7 дн." value={fmt(sum.users.active_7d)} />
            <Metric label="Статей" value={fmt(sum.content.published_posts)} />
            <Metric label="Промокодов" value={fmt(sum.promos_left)} />
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader><b>Трафик по дням</b></CardHeader>
        <CardBody>
          {series.length === 0 ? <Empty>Нет данных</Empty> : (
            <div style={{ display: "flex", alignItems: "flex-end", gap: 2, height: 140 }}>
              {series.map((p) => (
                <div key={p.date} title={`${p.date}: ${p.views} просмотров, ${p.uniques} уник.`}
                  style={{ flex: 1, height: `${(p.views / maxViews) * 100}%`, minHeight: 2, background: "var(--nc-accent, #3b5bdb)", borderRadius: 2 }} />
              ))}
            </div>
          )}
        </CardBody>
      </Card>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 16 }}>
        <Card>
          <CardHeader><b>Источники</b></CardHeader>
          <CardBody>
            {sources.length === 0 ? <Empty>Нет данных</Empty> : (
              <table style={{ width: "100%", borderCollapse: "collapse" }}>
                <tbody>
                  {sources.map((s) => (
                    <tr key={s.source}>
                      <td>{s.source}</td>
                      <td style={{ textAlign: "right" }}>{fmt(s.views)}</td>
                      <td style={{ textAlign: "right", opacity: 0.7 }}>{s.share}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardBody>
        </Card>
        <Card>
          <CardHeader><b>Популярные страницы</b></CardHeader>
          <CardBody>
            {pages.length === 0 ? <Empty>Нет данных</Empty> : (
              <table style={{ width: "100%", borderCollapse: "collapse" }}>
                <tbody>
                  {pages.map((p) => (
                    <tr key={p.path}>
                      <td>{p.path}</td>
                      <td style={{ textAlign: "right" }}>{fmt(p.views)}</td>
                      <td style={{ textAlign: "right", opacity: 0.7 }}>{p.avg_ms} мс</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </CardBody>
        </Card>
        <Card>
          <CardHeader><b>Устройства и браузеры</b></CardHeader>
          <CardBody>
            {!tech || tech.devices.length === 0 ? <Empty>Нет данных</Empty> : (
              <div style={{ display: "grid", gap: 6 }}>
                {tech.devices.map((d) => <div key={d.name}>{d.name}: {fmt(d.views)}</div>)}
                {tech.browsers.slice(0, 5).map((b) => <div key={b.name} style={{ opacity: 0.8 }}>{b.name}: {fmt(b.views)}</div>)}
              </div>
            )}
          </CardBody>
        </Card>
        <Card>
          <CardHeader><b>Гео</b></CardHeader>
          <CardBody>
            {!geo || (geo.cities.length === 0 && geo.countries.length === 0) ? <Empty>Нет данных</Empty> : (
              <div style={{ display: "grid", gap: 6 }}>
                {geo.countries.map((c) => <div key={c.name}>{c.name}: {fmt(c.views)}</div>)}
                {geo.cities.slice(0, 8).map((c) => <div key={c.name} style={{ opacity: 0.8 }}>{c.name}: {fmt(c.views)}</div>)}
              </div>
            )}
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader><b>Сейчас на сайте: {live?.visitors ?? 0}</b></CardHeader>
        <CardBody>
          {!live || live.events.length === 0 ? <Empty>Пока никого</Empty> : (
            <div style={{ display: "grid", gap: 4 }}>
              {live.events.slice(0, 15).map((e, i) => (
                <div key={i} style={{ display: "flex", gap: 12, opacity: 0.85 }}>
                  <span>{e.path}</span>
                  <span>{e.source}</span>
                  <span>{e.device}</span>
                  <span>{e.city}</span>
                </div>
              ))}
            </div>
          )}
        </CardBody>
      </Card>
    </div>
  );
}

function Metric({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div style={{ padding: 12, border: "1px solid var(--nc-border, #e5e7eb)", borderRadius: 10 }}>
      <div style={{ fontSize: 12, opacity: 0.7 }}>{label}</div>
      <div style={{ fontSize: 22, fontWeight: 700 }}>{value}</div>
      {sub ? <div style={{ fontSize: 12, opacity: 0.7 }}>{sub}</div> : null}
    </div>
  );
}
