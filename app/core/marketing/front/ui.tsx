// app/core/marketing/front/ui.tsx
//
// Админ-экран «Маркетинг»: план «Первые 10 платящих», отметка задач,
// лиды и затраты.

import { useCallback, useEffect, useState } from "react";
import { Button, Card, CardBody, CardHeader, Empty, Field, Loading, call, errorText, useAuth } from "@neurocad/module-entry";

type Task = {
  id: number; plan_id: number; phase: string; order: number; title: string;
  description: string; channel: string; priority: number; est_minutes: number;
  done: boolean; done_at: string | null; result_note: string; metric_leads: number; metric_cost: number;
};
type Plan = {
  plan: { id: number; title: string; goal: string; budget: number; starts_at: string; ends_at: string | null; is_active: boolean };
  phases: { name: string; tasks: Task[] }[];
  progress: { done: number; total: number; percent: number; remaining_minutes: number; remaining_hours: number; spent: number; budget_left: number; leads: number; cost_per_lead: number | null; published_posts: number };
};

const CHANNELS: Record<string, string> = { seo: "SEO", vk: "ВКонтакте", content: "Контент", crm: "Клиенты", growth: "Рост" };

export function MarketingScreen() {
  const { user } = useAuth();
  const isAdmin = (user?.role ?? "") === "admin";
  const [data, setData] = useState<Plan | null>(null);
  const [err, setErr] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setErr(""); setData(await call<Plan>("GET", "/api/marketing/plan")); }
    catch (e) { setErr(errorText(e)); }
  }, []);
  useEffect(() => { if (isAdmin) void load(); }, [isAdmin, load]);

  const patchTask = async (t: Task, body: Record<string, unknown>) => {
    setBusy(true);
    try { await call("PATCH", `/api/marketing/tasks/${t.id}`, { body }); await load(); }
    catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  };
  const addTask = async () => {
    if (!newTitle.trim()) return;
    setBusy(true);
    try { await call("POST", "/api/marketing/tasks", { body: { title: newTitle.trim(), channel: "growth" } }); setNewTitle(""); await load(); }
    catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  };
  const delTask = async (t: Task) => {
    setBusy(true);
    try { await call("DELETE", `/api/marketing/tasks/${t.id}`); await load(); }
    catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  };

  if (!isAdmin) return <Card><CardBody><Empty>Раздел доступен только администратору</Empty></CardBody></Card>;
  if (err) return <Card><CardBody>{err}</CardBody></Card>;
  if (!data) return <Loading label="Загрузка плана…" />;
  const p = data.progress;

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card>
        <CardHeader><b>{data.plan.title}</b></CardHeader>
        <CardBody>
          <div style={{ opacity: 0.8, marginBottom: 10 }}>{data.plan.goal}</div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: 10 }}>
            <Stat label="Выполнено" value={`${p.done}/${p.total}`} />
            <Stat label="Прогресс" value={`${p.percent}%`} />
            <Stat label="Осталось часов" value={`${p.remaining_hours}`} />
            <Stat label="Потрачено, ₽" value={`${p.spent}`} />
            <Stat label="Лиды" value={`${p.leads}`} />
            <Stat label="Стоимость лида, ₽" value={p.cost_per_lead == null ? "—" : `${p.cost_per_lead}`} />
            <Stat label="Статей опубликовано" value={`${p.published_posts}`} />
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader><b>Добавить задачу</b></CardHeader>
        <CardBody>
          <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
            <Field label="Название"><input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} style={{ minWidth: 280 }} /></Field>
            <Button disabled={busy} onClick={() => void addTask()}>Добавить</Button>
          </div>
        </CardBody>
      </Card>

      {data.phases.map((ph) => (
        <Card key={ph.name}>
          <CardHeader><b>{ph.name}</b></CardHeader>
          <CardBody>
            <div style={{ display: "grid", gap: 8 }}>
              {ph.tasks.map((t) => (
                <div key={t.id} style={{ display: "flex", gap: 10, alignItems: "flex-start", padding: "8px 10px", border: "1px solid var(--nc-border, #e5e7eb)", borderRadius: 8 }}>
                  <input type="checkbox" checked={t.done} disabled={busy}
                    onChange={(e) => void patchTask(t, { done: e.target.checked })} />
                  <div style={{ flex: 1 }}>
                    <div style={{ fontWeight: 600, textDecoration: t.done ? "line-through" : "none" }}>{t.title}</div>
                    <div style={{ opacity: 0.7, fontSize: 13 }}>{t.description}</div>
                    <div style={{ opacity: 0.6, fontSize: 12, marginTop: 2 }}>
                      {CHANNELS[t.channel] || t.channel} · приоритет {t.priority} · ~{t.est_minutes} мин.
                      {t.done_at ? ` · выполнено ${t.done_at}` : ""}
                    </div>
                  </div>
                  <Button disabled={busy} onClick={() => void delTask(t)}>×</Button>
                </div>
              ))}
            </div>
          </CardBody>
        </Card>
      ))}
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ padding: 10, border: "1px solid var(--nc-border, #e5e7eb)", borderRadius: 8 }}>
      <div style={{ fontSize: 12, opacity: 0.7 }}>{label}</div>
      <div style={{ fontSize: 20, fontWeight: 700 }}>{value}</div>
    </div>
  );
}
