// app/core/billing_reg/front/ui.tsx
//
// Экран «Биллинг»: баланс, история (дни с раскрытием), промокод.
// API: /api/billing/balance, /api/billing/days, /api/billing/days/{day},
//      /api/billing/history.

import { useCallback, useEffect, useState } from "react";
import { Badge, Button, Card, CardBody, CardHeader, Empty, Loading, call, errorText, useNavigate } from "@neurocad/module-entry";

type Balance = {
  balance_rub: number;
  has_balance: boolean;
  topped_up_rub: number;
  spent_rub: number;
  currency: string;
};

type DayItem = {
  day: string;
  spent_rub: number;
  topped_up_rub: number;
  ops: number;
  has_spending: boolean;
};

type Tx = {
  id: number;
  ts: string;
  kind: string;
  service: string;
  amount_rub: number;
  balance_after_rub: number;
  description: string;
  ref_type: string;
  ref_id: string;
};

type Usage = {
  id: number;
  ts: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_rub: number;
  kind: string;
};

type DayDetail = {
  day: string;
  spent_rub: number;
  topped_up_rub: number;
  transactions: Tx[];
  usage: Usage[];
};

/** call() преобразует snake_case JSON → camelCase; тут типы и чтение — snake_case.
 *  Возвращаем объекты к snake_case рекурсивно. */
function snakeKeys<T = unknown>(v: unknown): T {
  if (Array.isArray(v)) return v.map((x) => snakeKeys(x)) as unknown as T;
  if (v && typeof v === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, val] of Object.entries(v as Record<string, unknown>)) {
      const sk = k.replace(/[A-Z]/g, (m) => `_${m.toLowerCase()}`);
      out[sk] = snakeKeys(val);
    }
    return out as T;
  }
  return v as T;
}

const muted = { color: "var(--text-muted, #6b7789)" } as const;

const rub = (v: unknown) => {
  const n = typeof v === "number" && Number.isFinite(v) ? v : 0;
  return n.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " ₽";
};

const KIND_LABEL: Record<string, string> = {
  topup: "Пополнение",
  bonus: "Бонус",
  refund: "Возврат",
  charge: "Списание",
  adjust: "Корректировка остатка",
};

const dayLabel = (day: string) => {
  const [y, m, d] = day.split("-");
  return `${d}.${m}.${y}`;
};

export function BillingScreen() {
  const navigate = useNavigate();
  const [bal, setBal] = useState<Balance | null>(null);
  const [days, setDays] = useState<DayItem[]>([]);
  const [openDay, setOpenDay] = useState<string>("");
  const [detail, setDetail] = useState<DayDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    try {
      const [b, d] = await Promise.all([
        call<Balance>("GET", "/api/billing/balance"),
        call<{ items: DayItem[] }>("GET", "/api/billing/days?days=30"),
      ]);
      setBal(snakeKeys<Balance>(b));
      setDays(snakeKeys<{ items: DayItem[] }>(d).items ?? []);
      setErr("");
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggleDay(day: string) {
    if (openDay === day) {
      setOpenDay("");
      setDetail(null);
      return;
    }
    setOpenDay(day);
    setDetail(null);
    try {
      const d = await call<DayDetail>("GET", `/api/billing/days/${day}`);
      setDetail(snakeKeys<DayDetail>(d));
    } catch (e) {
      setMsg(errorText(e));
    }
  }


  if (loading && !bal) return <Loading label="Загрузка…" />;
  if (!bal) {
    return (
      <div className="page" style={{ padding: 16 }}>
        <Card>
          <CardBody>
            <Empty title="Не удалось загрузить баланс" description={err} />
            <div style={{ marginTop: 10 }}>
              <Button onClick={() => void load()}>Повторить</Button>
            </div>
          </CardBody>
        </Card>
      </div>
    );
  }

  return (
    <div className="page" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 14 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <h1 style={{ margin: 0, fontSize: 22 }}>Баланс</h1>
        <span style={{ flex: 1 }} />
        <Button variant="primary" size="sm" onClick={() => navigate("/billing-count")}>Пополнить счёт</Button>
        <Button size="sm" onClick={() => void load()}>Обновить</Button>
      </div>

      {msg ? <Badge kind="accent">{msg}</Badge> : null}

      <Card>
        <CardBody>
          <div style={{ display: "flex", alignItems: "baseline", gap: 14, flexWrap: "wrap" }}>
            <div style={{ fontSize: 34, fontWeight: 700 }}>{rub(bal.balance_rub)}</div>
            <span style={muted}>
              пополнено: {rub(bal.topped_up_rub)} · потрачено: {rub(bal.spent_rub)}
            </span>
          </div>
          <div style={{ marginTop: 8, fontSize: 13, ...muted }}>
            {bal.has_balance
              ? "Баланс пополнен — доступен."
              : "Баланс пуст — пополните личный счёт, чтобы пользоваться сервисом."}
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="История операций (30 дней)" />
        <CardBody>
          {days.length === 0 ? (
            <span style={muted}>Операций пока не было.</span>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {days.map((d) => (
                <div key={d.day}>
                  <div
                    style={{
                      display: "flex", alignItems: "center", gap: 10, fontSize: 14,
                      cursor: "pointer", padding: "6px 8px", borderRadius: 8,
                      background: openDay === d.day ? "var(--bg-subtle, #eef2f7)" : "transparent",
                    }}
                    onClick={() => void toggleDay(d.day)}
                  >
                    <span style={{ width: 16, ...muted }}>{openDay === d.day ? "▾" : "▸"}</span>
                    <b>{dayLabel(d.day)}</b>
                    <span style={{ flex: 1 }} />
                    {d.topped_up_rub > 0 ? <Badge kind="ok">+{rub(d.topped_up_rub)}</Badge> : null}
                    {d.has_spending ? <Badge kind="warn">−{rub(d.spent_rub)}</Badge> : null}
                    <span style={{ fontSize: 12, ...muted }}>операций: {d.ops}</span>
                  </div>

                  {openDay === d.day ? (
                    <div style={{ margin: "4px 0 10px 26px", fontSize: 13 }}>
                      {detail === null ? (
                        <span style={muted}>Загрузка…</span>
                      ) : (
                        <>
                          {detail.transactions.length > 0 ? (
                            <table style={{ width: "100%", borderCollapse: "collapse", marginBottom: 10 }}>
                              <thead>
                                <tr style={{ textAlign: "left", ...muted }}>
                                  <th style={{ padding: "4px 6px" }}>Время</th>
                                  <th style={{ padding: "4px 6px" }}>Операция</th>
                                  <th style={{ padding: "4px 6px" }}>Описание</th>
                                  <th style={{ padding: "4px 6px", textAlign: "right" }}>Сумма</th>
                                  <th style={{ padding: "4px 6px", textAlign: "right" }}>Баланс</th>
                                </tr>
                              </thead>
                              <tbody>
                                {detail.transactions.map((t) => (
                                  <tr key={t.id} style={{ borderTop: "1px solid var(--line, #e4e9f0)" }}>
                                    <td style={{ padding: "4px 6px", ...muted }}>
                                      {(t.ts || "").slice(11, 16)}
                                    </td>
                                    <td style={{ padding: "4px 6px" }}>{KIND_LABEL[t.kind] || t.kind}</td>
                                    <td style={{ padding: "4px 6px" }}>{t.description || t.service}</td>
                                    <td
                                      style={{
                                        padding: "4px 6px", textAlign: "right",
                                        color: t.amount_rub < 0 ? "var(--danger, #c4473f)" : "var(--ok, #2e7d32)",
                                      }}
                                    >
                                      {t.amount_rub < 0 ? "" : "+"}
                                      {rub(t.amount_rub)}
                                    </td>
                                    <td style={{ padding: "4px 6px", textAlign: "right", ...muted }}>
                                      {rub(t.balance_after_rub)}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          ) : null}

                          {detail.usage.length > 0 ? (
                            <>
                              <div style={{ fontWeight: 600, marginBottom: 4, ...muted }}>
                                Расход по запросам к модели
                              </div>
                              <table style={{ width: "100%", borderCollapse: "collapse" }}>
                                <thead>
                                  <tr style={{ textAlign: "left", ...muted }}>
                                    <th style={{ padding: "4px 6px" }}>Время</th>
                                    <th style={{ padding: "4px 6px" }}>Модель</th>
                                    <th style={{ padding: "4px 6px", textAlign: "right" }}>Вход</th>
                                    <th style={{ padding: "4px 6px", textAlign: "right" }}>Выход</th>
                                    <th style={{ padding: "4px 6px", textAlign: "right" }}>Кэш</th>
                                    <th style={{ padding: "4px 6px", textAlign: "right" }}>Стоимость</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {detail.usage.map((u) => (
                                    <tr key={u.id} style={{ borderTop: "1px solid var(--line, #e4e9f0)" }}>
                                      <td style={{ padding: "4px 6px", ...muted }}>{(u.ts || "").slice(11, 16)}</td>
                                      <td style={{ padding: "4px 6px" }}>{u.model}</td>
                                      <td style={{ padding: "4px 6px", textAlign: "right" }}>{u.input_tokens}</td>
                                      <td style={{ padding: "4px 6px", textAlign: "right" }}>{u.output_tokens}</td>
                                      <td style={{ padding: "4px 6px", textAlign: "right" }}>
                                        {u.cache_read_tokens + u.cache_write_tokens > 0
                                          ? u.cache_read_tokens + u.cache_write_tokens
                                          : "—"}
                                      </td>
                                      <td style={{ padding: "4px 6px", textAlign: "right" }}>{rub(u.cost_rub)}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </>
                          ) : null}
                        </>
                      )}
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
