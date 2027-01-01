// app/core/crm/front/ui.tsx
//
// Админ-экран «CRM»: список клиентов с фильтрами, карточка с действиями
// (Pro, блокировка, подтверждение email, заметка, удаление/восстановление).

import { useCallback, useEffect, useState } from "react";
import { Button, Card, CardBody, CardHeader, Empty, Field, Loading, call, errorText, useAuth } from "@neurocad/module-entry";

type Client = {
  id: number; email: string; plan: "free" | "pro"; pro_until: string | null;
  pro_days_left: number; is_active: boolean; is_verified: boolean; is_superuser: boolean;
  messages_today: number; created_at: string | null; last_login_at: string | null;
  note: string; signup_source: string; source_display: string; chats: number;
  city?: string; country?: string; device?: string; is_deleted?: boolean;
};
type ClientsResp = { items: Client[]; total: number; stats: { all: number; pro: number; free: number; blocked: number; unverified: number } };

export function CrmScreen() {
  const { user } = useAuth();
  const isAdmin = (user?.role ?? "") === "admin";
  const [q, setQ] = useState("");
  const [plan, setPlan] = useState("");
  const [status, setStatus] = useState("");
  const [data, setData] = useState<ClientsResp | null>(null);
  const [selected, setSelected] = useState<Client | null>(null);
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setErr("");
      const params = new URLSearchParams({ limit: "200" });
      if (q) params.set("q", q);
      if (plan) params.set("plan", plan);
      if (status) params.set("status", status);
      setData(await call<ClientsResp>("GET", `/api/crm/clients?${params.toString()}`));
    } catch (e) {
      setErr(errorText(e));
    }
  }, [q, plan, status]);

  useEffect(() => { if (isAdmin) void load(); }, [isAdmin, load]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try { await fn(); await load(); } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  };

  if (!isAdmin) return <Card><CardBody><Empty>Раздел доступен только администратору</Empty></CardBody></Card>;
  if (err) return <Card><CardBody>{err}</CardBody></Card>;
  if (!data) return <Loading label="Загрузка клиентов…" />;

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card>
        <CardHeader>
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
            <b>Клиенты</b>
            <span style={{ opacity: 0.7 }}>
              всего {data.stats.all} · Pro {data.stats.pro} · Free {data.stats.free} · заблок. {data.stats.blocked}
            </span>
            <span style={{ flex: 1 }} />
            <Field label="Поиск">
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="email или заметка" />
            </Field>
            <Field label="Тариф">
              <select value={plan} onChange={(e) => setPlan(e.target.value)}>
                <option value="">все</option><option value="pro">Pro</option><option value="free">Free</option>
              </select>
            </Field>
            <Field label="Статус">
              <select value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">все</option><option value="active">активные</option>
                <option value="blocked">заблокированные</option><option value="unverified">не подтверждён</option>
              </select>
            </Field>
            <Button onClick={() => void load()}>Обновить</Button>
          </div>
        </CardHeader>
        <CardBody>
          {data.items.length === 0 ? <Empty>Клиентов не найдено</Empty> : (
            <div style={{ display: "grid", gap: 4 }}>
              {data.items.map((c) => (
                <div key={c.id} onClick={() => { setSelected(c); setNote(c.note || ""); }}
                  style={{ display: "flex", gap: 12, padding: "8px 10px", cursor: "pointer",
                    border: `1px solid ${selected?.id === c.id ? "var(--nc-accent, #3b5bdb)" : "var(--nc-border, #e5e7eb)"}`, borderRadius: 8 }}>
                  <span style={{ flex: 1 }}>{c.email}</span>
                  <span>{c.plan === "pro" ? `Pro (${c.pro_days_left} дн.)` : "Free"}</span>
                  <span>{c.is_active ? "активен" : "заблокирован"}</span>
                  <span style={{ opacity: 0.6 }}>чатов: {c.chats}</span>
                </div>
              ))}
            </div>
          )}
        </CardBody>
      </Card>

      {selected ? (
        <Card>
          <CardHeader>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <b>{selected.email}</b>
              <span style={{ opacity: 0.7 }}>#{selected.id} · {selected.plan === "pro" ? "Pro" : "Free"}</span>
              <span style={{ flex: 1 }} />
              <Button onClick={() => setSelected(null)}>Закрыть</Button>
            </div>
          </CardHeader>
          <CardBody>
            <div style={{ display: "grid", gap: 12 }}>
              <div>Создан: {selected.created_at || "—"} · Вход: {selected.last_login_at || "—"} · Источник: {selected.source_display}</div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <Button disabled={busy} onClick={() => void act(() => call("POST", `/api/crm/clients/${selected.id}/pro`, { body: { days: 30 } }))}>Pro +30 дн.</Button>
                <Button disabled={busy} onClick={() => void act(() => call("POST", `/api/crm/clients/${selected.id}/pro`, { body: { days: 0 } }))}>Отключить Pro</Button>
                <Button disabled={busy} onClick={() => void act(() => call("POST", `/api/crm/clients/${selected.id}/verify`, { body: {} }))}>Подтвердить email</Button>
                <Button disabled={busy} onClick={() => void act(() => call("POST", `/api/crm/clients/${selected.id}/block`, { body: { block: selected.is_active } }))}>
                  {selected.is_active ? "Заблокировать" : "Разблокировать"}
                </Button>
                {selected.is_deleted ? (
                  <Button disabled={busy} onClick={() => void act(() => call("POST", `/api/crm/clients/${selected.id}/restore`, { body: {} }))}>Восстановить</Button>
                ) : (
                  <Button disabled={busy} onClick={() => void act(() => call("DELETE", `/api/crm/clients/${selected.id}`))}>Удалить</Button>
                )}
              </div>
              <Field label="Заметка">
                <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} style={{ width: "100%" }} />
              </Field>
              <div>
                <Button disabled={busy} onClick={() => void act(() => call("POST", `/api/crm/clients/${selected.id}/note`, { body: { note } }))}>Сохранить заметку</Button>
              </div>
            </div>
          </CardBody>
        </Card>
      ) : null}
    </div>
  );
}
